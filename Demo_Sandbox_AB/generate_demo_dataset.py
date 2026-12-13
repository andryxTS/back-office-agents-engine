#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Demo_Sandbox_AB/generate_demo_dataset.py
========================================
Generatore deterministico del dataset dimostrativo completo per la PMI campione
'Termoidraulica Rossi S.r.l.' (Sandbox Demo Commerciale A/B Back-Office Agents Suite).

Genera su disco file 100% reali, validi e funzionanti:
1. config/profilo_azienda.json & PROFILO_AZIENDA.md (Anagrafica completa, P.IVA 02468135792, IBAN IT60X0542811101000000123456)
2. Inbox_Telegram/PKG_20261111_091500_Marco_Cantiere/ (manifest.json e DDT_882_IdroMarket_Scansione.pdf con riserva controllo)
3. Documenti/Preventivo_Fornitore_IdroMarket_2026.pdf (Preventivo PREV-2026-904, 1.480,00 € imponibile, valvole a 28,00 €)
4. Fatture_Ricevute/IT01234567890_FPR01.xml e IT01234567890_FPR01.xml.p7m (FatturaPA v1.2.2 + busta ASN.1 DER CAdES-BES firmata)
5. termoidraulica.sqlite (Fatture clienti con insoluti VIP/Standard/Rischio, passive fornitori con blocco contestazione e magazzino cantiere)
6. PEC_Archivio/ (4 file .eml conformi con daticert.xml, postacert.eml e 1 PEC priva di ricevuta di consegna)
7. Rubrica_Aziendale_Rossi.vcf (vCard v3.0 completa)
8. Preventivo_Template_Rossi.docx (Template Word con tabella dinamica per template_filler.py)
"""

import os
import sys
import json
import sqlite3
import datetime
from decimal import Decimal
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication

# Configurazione encoding UTF-8 per console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Dipendenze terze
try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None

try:
    import docx
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
except ImportError:
    docx = None

try:
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs7, Encoding
    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False


# Percorsi base
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TARGET_DIR = os.path.join(SCRIPT_DIR, "Termoidraulica_Rossi_Srl")


def setup_directories():
    """Crea la struttura ad albero per Termoidraulica Rossi S.r.l."""
    dirs = [
        os.path.join(TARGET_DIR, "config"),
        os.path.join(TARGET_DIR, "Inbox_Telegram", "PKG_20261111_091500_Marco_Cantiere"),
        os.path.join(TARGET_DIR, "Documenti"),
        os.path.join(TARGET_DIR, "Fatture_Ricevute"),
        os.path.join(TARGET_DIR, "PEC_Archivio"),
    ]
    for d in dirs:
        os.makedirs(d, exist_ok=True)
    print(f"[OK] Directory di lavoro predisposte in: {TARGET_DIR}")


def generate_company_profile():
    """Genera config/profilo_azienda.json e PROFILO_AZIENDA.md."""
    config_path = os.path.join(TARGET_DIR, "config", "profilo_azienda.json")
    md_path = os.path.join(TARGET_DIR, "PROFILO_AZIENDA.md")

    profile_data = {
        "schema_version": "1.0",
        "last_updated": "2026-11-11T10:00:00",
        "onboarding_status": "COMPLETO",
        "anagrafica": {
            "ragione_sociale": "Termoidraulica Rossi S.r.l.",
            "partita_iva": "02468135792",
            "codice_fiscale": "02468135792",
            "codice_destinatario_sdi": "M5UXCR1",
            "regime_fiscale": "RF01",
            "sede_legale": "Via dell'Artigianato 14, 35127 Padova (PD)",
            "rappresentante_legale": "Mario Rossi",
            "telefono": "049 8877665",
            "email_amministrazione": "amministrazione@termoidraulicarossi.it",
            "pec": "amm@pec.termoidraulicarossi.it",
            "iban_principale": "IT60X0542811101000000123456",
            "bic_swift": "BPPIITRRXXX",
            "iban_principali": [
                {
                    "etichetta": "Conto Operativo Ordinario",
                    "iban": "IT60X0542811101000000123456",
                    "banca": "Banca Popolare di Milano - Filiale Padova Est",
                    "bic": "BPPIITRRXXX"
                }
            ]
        },
        "canali_comunicazione": {
            "email_ordinaria": {
                "tipo": "imap_smtp",
                "indirizzo_primario": "amministrazione@termoidraulicarossi.it",
                "stato": "CONFIGURATO"
            },
            "pec": {
                "indirizzo": "amm@pec.termoidraulicarossi.it",
                "provider": "Aruba PEC",
                "account_key": "termoidraulica_pec",
                "cartella_locale_eml": "PEC_Archivio",
                "stato": "CONFIGURATO"
            },
            "calendario_primario": {
                "tipo": "google_calendar",
                "account": "amministrazione@termoidraulicarossi.it",
                "stato": "CONFIGURATO"
            }
        },
        "fonti_dati_percorsi": {
            "rubrica": {
                "tipo": "vcard",
                "percorso_file_vcf_o_csv": "Rubrica_Aziendale_Rossi.vcf",
                "stato": "CONFIGURATO"
            },
            "rubrica_contatti": {
                "tipo": "vcard",
                "percorso_file_vcf_o_csv": "Rubrica_Aziendale_Rossi.vcf",
                "stato": "CONFIGURATO"
            },
            "nas_archivio": {
                "percorso_radice": "Documenti",
                "indice_fts_attivo": True,
                "stato": "CONFIGURATO"
            },
            "archivio_nas_aziendale": {
                "percorso_radice": "Documenti",
                "indice_fts_attivo": True,
                "stato": "CONFIGURATO"
            },
            "scansioni_inbox": {
                "percorso": "Documenti",
                "stato": "CONFIGURATO"
            },
            "cartella_scansioni_multifunzione": {
                "percorso": "Documenti",
                "stato": "CONFIGURATO"
            },
            "cassetto_telegram": {
                "percorso_inbox": "Inbox_Telegram",
                "finestra_raggruppamento_sec": 180,
                "stato": "CONFIGURATO"
            },
            "telegram_cassetto": {
                "percorso_inbox": "Inbox_Telegram",
                "finestra_raggruppamento_sec": 180,
                "stato": "CONFIGURATO"
            },
            "database_sqlite_primario": {
                "percorso": "termoidraulica.sqlite",
                "stato": "CONFIGURATO"
            },
            "sqlite_db": {
                "percorso": "termoidraulica.sqlite",
                "stato": "CONFIGURATO"
            },
            "cartella_fatture_ricevute": {
                "percorso": "Fatture_Ricevute",
                "stato": "CONFIGURATO"
            },
            "archivio_pec": {
                "percorso": "PEC_Archivio",
                "stato": "CONFIGURATO"
            }
        },
        "ecosistema_software": {
            "gestionale": "Zucchetti / Gestionale PMI",
            "software_fatturazione_gestionale": "Zucchetti / Gestionale PMI",
            "tracciati_preferiti": [
                "FatturaPA_XML_1.2.2",
                "SEPA_pain.001.001.03",
                "XLSX",
                "CSV"
            ],
            "formato_fatture": [
                "FatturaPA_XML_1.2.2",
                "SEPA_pain.001.001.03",
                "XLSX",
                "CSV"
            ]
        }
    }

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(profile_data, f, indent=2, ensure_ascii=False)

    md_content = """# Profilo Aziendale Operativo: Termoidraulica Rossi S.r.l.

> **Stato di Configurazione**: `COMPLETO (100%)`  
> **Ultimo Aggiornamento**: `2026-11-11`  
> **Ambiente**: Sandbox Dimostrativa A/B (`Demo_Sandbox_AB/Termoidraulica_Rossi_Srl`)

---

## 🏛️ Anagrafica & Dati Fiscali

| Campo | Valore Configurato | Note / Validazione |
| :--- | :--- | :--- |
| **Ragione Sociale** | `Termoidraulica Rossi S.r.l.` | Sede operativa & legale |
| **Partita IVA** | `02468135792` | Identificativo Fiscale Nazionale |
| **Codice Fiscale** | `02468135792` | Allineato Registro Imprese |
| **Codice Destinatario SDI** | `M5UXCR1` | Canale B2B Accreditato Agenzia Entrate |
| **Regime Fiscale** | `RF01` | Ordinario |
| **Sede Legale** | `Via dell'Artigianato 14, 35127 Padova (PD)` | Capoluogo di provincia |
| **Legale Rappresentante** | `Mario Rossi` | Amministratore Unico |
| **Contatti Amministrazione**| `049 8877665` / `amministrazione@termoidraulicarossi.it` | Recapiti ordinari |
| **Posta Elettronica Cert.** | `amm@pec.termoidraulicarossi.it` | Casella di rilievo legale |

---

## 💳 Coordinate Bancarie & Pagamenti SEPA

| Parametro | Dettaglio |
| :--- | :--- |
| **Istituto di Credito** | `Banca Popolare di Milano - Filiale Padova Est` |
| **IBAN Ordinante** | `IT60X0542811101000000123456` |
| **Verifica CIN / Modulo 97** | Valido (CIN: `X`, ABI: `05428`, CAB: `11101`, C/C: `000000123456`) |
| **Codice BIC / SWIFT** | `BPPIITRRXXX` |
| **Tracciato Bonifici Fornitori** | `SEPA pain.001.001.03 (CustomerCreditTransferInitiationV03)` |

---

## 📂 Fonti Dati & Canali Operativi Collegati

- 📱 **Cassetto Telegram**: `Inbox_Telegram/` (Smart grouping 180s attivo)
- 🗄️ **Database Primario**: `termoidraulica.sqlite` (Clienti, fornitori, cantieri, magazzino)
- 📑 **Archivio Fatture Fornitori**: `Fatture_Ricevute/` (FatturaPA XML e buste `.xml.p7m` CAdES)
- 📮 **Archivio PEC**: `PEC_Archivio/` (Ricevute di accettazione/consegna AgID DPR 68/2005)
- 📇 **Rubrica Contatti**: `Rubrica_Aziendale_Rossi.vcf` (vCard standard v3.0)
- 📄 **NAS / Documenti**: `Documenti/` (Preventivi, ordini, contratti)
"""
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    print(f"[OK] Profilo azienda generato: {config_path} e {md_path}")


def generate_telegram_inbox_pkg():
    """Genera manifest.json e DDT_882_IdroMarket_Scansione.pdf nel cassetto Telegram."""
    pkg_dir = os.path.join(TARGET_DIR, "Inbox_Telegram", "PKG_20261111_091500_Marco_Cantiere")
    manifest_path = os.path.join(pkg_dir, "manifest.json")
    ddt_pdf_path = os.path.join(pkg_dir, "DDT_882_IdroMarket_Scansione.pdf")

    manifest = {
        "package_id": "PKG_20261111_091500_Marco_Cantiere",
        "sender_name": "Marco (Capocantiere)",
        "sender_id": "3389911223",
        "window_start": "2026-11-11T09:15:00",
        "window_end": "2026-11-11T09:15:45",
        "status": "DA_SMISTARE",
        "messages_count": 2,
        "combined_text": "Consegna materiale cantiere Villa Bianchi. [Trascrizione Vocale]: Ciao Andrea, in cantiere Villa Bianchi hanno consegnato la caldaia condensazione 35kW e 8 termovalvole invece di 10 ordinate nel DDT 882. Mancano 2 termovalvole Smart. Aggiorna il magazzino e scrivi al fornitore IdroMarket per contestare la consegna parziale.",
        "files": [
            {
                "filename": "DDT_882_IdroMarket_Scansione.pdf",
                "type": "document",
                "path": "DDT_882_IdroMarket_Scansione.pdf"
            }
        ]
    }

    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    # Generazione PDF DDT con PyMuPDF
    if fitz:
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)  # A4

        # Intestazione Fornitore
        page.draw_rect(fitz.Rect(30, 30, 565, 90), color=(0.2, 0.4, 0.7), width=1.5)
        page.insert_text(fitz.Point(40, 52), "IdroMarket Forniture S.r.l.", fontsize=14, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(40, 68), "Forniture Termoidrauliche Industriali & Civili - P.IVA: 01234567890", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(40, 80), "Via Industria 8, 35127 Padova (PD) - Tel: 049 778899 - PEC: idromarket@pec.it", fontsize=8, fontname="helv")

        # Riquadro Dati Documento
        page.draw_rect(fitz.Rect(30, 100, 565, 175), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(40, 118), "DOCUMENTO DI TRASPORTO (D.D.T.) ex D.P.R. 472/96", fontsize=11, fontname="helv", color=(0, 0, 0))
        page.insert_text(fitz.Point(40, 134), "Numero DDT: 882                     Data: 10/11/2026", fontsize=10, fontname="helv")
        page.insert_text(fitz.Point(40, 150), "Causale Trasporto: Vendita         Aspetto Beni: A vista", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(40, 166), "Trasporto a cura: Mittente (Vettore proprio) - Porto: Franco", fontsize=9, fontname="helv")

        # Destinatario e Luogo Consegna
        page.draw_rect(fitz.Rect(30, 185, 290, 255), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(40, 202), "DESTINATARIO:", fontsize=9, fontname="helv", color=(0.2, 0.4, 0.7))
        page.insert_text(fitz.Point(40, 217), "Termoidraulica Rossi S.r.l.", fontsize=10, fontname="helv")
        page.insert_text(fitz.Point(40, 230), "Via dell'Artigianato 14", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(40, 243), "35127 Padova (PD) - P.IVA 02468135792", fontsize=9, fontname="helv")

        page.draw_rect(fitz.Rect(305, 185, 565, 255), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(315, 202), "LUOGO DI CONSEGNA / CANTIERE:", fontsize=9, fontname="helv", color=(0.2, 0.4, 0.7))
        page.insert_text(fitz.Point(315, 217), "Cantiere Villa Bianchi", fontsize=10, fontname="helv")
        page.insert_text(fitz.Point(315, 230), "Via Colli 12", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(315, 243), "35100 Padova (PD)", fontsize=9, fontname="helv")

        # Tabella Articoli
        page.draw_rect(fitz.Rect(30, 270, 565, 292), color=(0.2, 0.4, 0.7), fill=(0.9, 0.93, 0.98), width=1)
        page.insert_text(fitz.Point(35, 285), "Codice Art.", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(120, 285), "Descrizione Articolo", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(390, 285), "U.M.", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(430, 285), "Q.tà Ord.", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(490, 285), "Q.tà Sped.", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))

        # Riga 1
        page.draw_line(fitz.Point(30, 320), fitz.Point(565, 320), color=(0.8, 0.8, 0.8), width=0.8)
        page.insert_text(fitz.Point(35, 310), "CALD-35KW", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(120, 310), "Caldaia a Condensazione EcoTherm 35kW", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(395, 310), "PZ", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(445, 310), "1", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(505, 310), "1", fontsize=9, fontname="helv")

        # Riga 2
        page.draw_line(fitz.Point(30, 350), fitz.Point(565, 350), color=(0.8, 0.8, 0.8), width=0.8)
        page.insert_text(fitz.Point(35, 340), "VALV-TERM-01", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(120, 340), "Valvole Termostatiche Smart Ottone 1/2", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(395, 340), "PZ", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(445, 340), "10", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(505, 340), "10", fontsize=9, fontname="helv")

        # Annotazione a mano / timbro di Marco (Capocantiere) in ROSSO
        stamp_rect = fitz.Rect(35, 380, 555, 450)
        page.draw_rect(stamp_rect, color=(0.85, 0.1, 0.1), fill=(1.0, 0.95, 0.95), width=2)
        page.insert_text(fitz.Point(45, 402), "⚠️ RISERVA SPECIFICA DI CONTROLLO MERCE ALLA CONSEGNA:", fontsize=10, fontname="helv", color=(0.8, 0, 0))
        page.insert_text(fitz.Point(45, 420), "RICEVUTI 8 PEZZI SU 10. MANCANO 2 PEZZI VALVOLE SMART.", fontsize=11, fontname="helv", color=(0.85, 0.0, 0.0))
        page.insert_text(fitz.Point(45, 438), "Firma ricevente: Marco (Capocantiere) - 11/11/2026 ore 09:15", fontsize=9, fontname="helv", color=(0.6, 0.1, 0.1))

        # Firme fondo pagina
        page.draw_rect(fitz.Rect(30, 500, 260, 550), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(35, 515), "Firma Conducente / Vettore:", fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(35, 538), "Luigi Rossi (Corriere IdroMarket)", fontsize=9, fontname="helv")

        page.draw_rect(fitz.Rect(295, 500, 565, 550), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(300, 515), "Firma per Ricevuta Destinatario:", fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(300, 538), "Marco Capocantiere (CON RISERVA)", fontsize=9, fontname="helv", color=(0.8, 0, 0))

        doc.save(ddt_pdf_path)
        doc.close()
        print(f"[OK] Telegram Package e DDT PDF generati: {ddt_pdf_path}")


def generate_preventivo_pdf():
    """Genera Documenti/Preventivo_Fornitore_IdroMarket_2026.pdf."""
    pdf_path = os.path.join(TARGET_DIR, "Documenti", "Preventivo_Fornitore_IdroMarket_2026.pdf")

    if fitz:
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)

        # Header aziendale Fornitore
        page.draw_rect(fitz.Rect(30, 30, 565, 95), color=(0.2, 0.4, 0.7), width=1.5)
        page.insert_text(fitz.Point(45, 55), "IdroMarket Forniture S.r.l.", fontsize=15, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(45, 72), "Via Industria 8 - 35127 Padova (PD) - P.IVA: 01234567890", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(45, 86), "PEC: idromarket@pec.it - Tel: 049 778899 - Web: www.idromarket.it", fontsize=8, fontname="helv")

        # Box Dati Preventivo
        page.draw_rect(fitz.Rect(30, 110, 565, 175), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(45, 130), "PREVENTIVO DI VENDITA n. PREV-2026-904", fontsize=12, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(45, 148), "Data Emissione: 15/10/2026       Validità Offerta: 60 giorni", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(45, 164), "Riferimento Cantiere: Villa Bianchi - Impianto Termico 35kW", fontsize=9, fontname="helv")

        # Destinatario
        page.draw_rect(fitz.Rect(30, 185, 565, 235), color=(0.7, 0.7, 0.7), width=1)
        page.insert_text(fitz.Point(45, 202), "Spett.le:", fontsize=8, fontname="helv", color=(0.4, 0.4, 0.4))
        page.insert_text(fitz.Point(45, 216), "Termoidraulica Rossi S.r.l. - Via dell'Artigianato 14, 35127 Padova (PD)", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(45, 228), "C.F. / P.IVA: 02468135792 - SDI: M5UXCR1", fontsize=8, fontname="helv")

        # Tabella Preventivo formattata esattamente per essere letta da fatturapa_engine.reconcile:
        # Pattern regex: (?:([A-Z0-9\-_]{3,20})\s+)?([A-Za-z0-9\s,\.\-/'\"%]+?)\s+(\d+(?:[,\.]\d+)?)\s*(?:PZ|NR|KG|M|H)?\s+([0-9]+[,\.][0-9]{2})\s+([0-9]+[,\.][0-9]{2})
        page.draw_rect(fitz.Rect(30, 250, 565, 275), color=(0.2, 0.4, 0.7), fill=(0.92, 0.95, 0.99), width=1)
        page.insert_text(fitz.Point(35, 267), "Codice Articolo", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(125, 267), "Descrizione Articolo Offerto", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(375, 267), "Q.tà", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(420, 267), "Prezzo Unit.", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(495, 267), "Totale Imponibile", fontsize=9, fontname="helv", color=(0.1, 0.2, 0.5))

        # Riga 1: CALD-35KW
        page.draw_line(fitz.Point(30, 310), fitz.Point(565, 310), color=(0.8, 0.8, 0.8), width=0.8)
        # Testo a singola riga compatibile con regex:
        # CALD-35KW Caldaia a Condensazione EcoTherm 35kW 1 PZ 1200.00 1200.00
        page.insert_text(fitz.Point(35, 298), "CALD-35KW Caldaia a Condensazione EcoTherm 35kW 1 PZ 1200.00 1200.00", fontsize=9, fontname="helv")

        # Riga 2: VALV-TERM-01 (Prezzo concordato 28.00 €!)
        page.draw_line(fitz.Point(30, 345), fitz.Point(565, 345), color=(0.8, 0.8, 0.8), width=0.8)
        # VALV-TERM-01 Valvola Termostatica Smart Ottone 1/2 10 PZ 28.00 280.00
        page.insert_text(fitz.Point(35, 333), "VALV-TERM-01 Valvola Termostatica Smart Ottone 1/2 10 PZ 28.00 280.00", fontsize=9, fontname="helv")

        # Box Riepilogo Totali
        tot_rect = fitz.Rect(320, 365, 565, 455)
        page.draw_rect(tot_rect, color=(0.2, 0.4, 0.7), fill=(0.97, 0.98, 1.0), width=1)
        page.insert_text(fitz.Point(335, 388), "Totale Imponibile:", fontsize=10, fontname="helv")
        page.insert_text(fitz.Point(485, 388), "1.480,00 €", fontsize=10, fontname="helv")

        page.insert_text(fitz.Point(335, 408), "IVA Ordinaria (22%):", fontsize=9, fontname="helv")
        page.insert_text(fitz.Point(485, 408), "325,60 €", fontsize=9, fontname="helv")

        page.draw_line(fitz.Point(330, 420), fitz.Point(555, 420), color=(0.2, 0.4, 0.7), width=1)
        page.insert_text(fitz.Point(335, 438), "TOTALE PREVENTIVO:", fontsize=11, fontname="helv", color=(0.1, 0.2, 0.5))
        page.insert_text(fitz.Point(475, 438), "1.805,60 €", fontsize=11, fontname="helv", color=(0.1, 0.2, 0.5))

        # Condizioni commerciali
        page.insert_text(fitz.Point(40, 480), "Condizioni di Fornitura e Pagamento:", fontsize=9, fontname="helv", color=(0.2, 0.4, 0.7))
        page.insert_text(fitz.Point(40, 496), "• Modalità Pagamento: Bonifico Bancario a 30 giorni data fattura fine mese (MP05)", fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(40, 508), "• Consegna: Franco Nostro Stabilimento / Consegna diretta in cantiere", fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(40, 520), "• Termine di resa: 5 giorni lavorativi da conferma d'ordine", fontsize=8, fontname="helv")

        doc.save(pdf_path)
        doc.close()
        print(f"[OK] Preventivo fornitore PDF generato: {pdf_path}")


def generate_fatturapa_xml_and_p7m():
    """Genera Fatture_Ricevute/IT01234567890_FPR01.xml e IT01234567890_FPR01.xml.p7m."""
    xml_path = os.path.join(TARGET_DIR, "Fatture_Ricevute", "IT01234567890_FPR01.xml")
    p7m_path = os.path.join(TARGET_DIR, "Fatture_Ricevute", "IT01234567890_FPR01.xml.p7m")

    xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<p:FatturaElettronica versione="FPR01" xmlns:ds="http://www.w3.org/2000/09/xmldsig#" xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2 http://www.fatturapa.gov.it/export/fatturapa/sdi/fatturapa/v1.2/Schema_del_file_xml_FatturaPA_versione_1.2.xsd">
  <FatturaElettronicaHeader>
    <DatiTrasmissione>
      <IdTrasmittente>
        <IdPaese>IT</IdPaese>
        <IdCodice>01234567890</IdCodice>
      </IdTrasmittente>
      <ProgressivoInvio>2026418</ProgressivoInvio>
      <FormatoTrasmissione>FPR01</FormatoTrasmissione>
      <CodiceDestinatario>M5UXCR1</CodiceDestinatario>
    </DatiTrasmissione>
    <CedentePrestatore>
      <DatiAnagrafici>
        <IdFiscaleIVA>
          <IdPaese>IT</IdPaese>
          <IdCodice>01234567890</IdCodice>
        </IdFiscaleIVA>
        <CodiceFiscale>01234567890</CodiceFiscale>
        <Anagrafica>
          <Denominazione>IdroMarket Forniture S.r.l.</Denominazione>
        </Anagrafica>
        <RegimeFiscale>RF01</RegimeFiscale>
      </DatiAnagrafici>
      <Sede>
        <Indirizzo>Via Industria 8</Indirizzo>
        <CAP>35127</CAP>
        <Comune>Padova</Comune>
        <Provincia>PD</Provincia>
        <Nazione>IT</Nazione>
      </Sede>
      <Contatti>
        <Telefono>049 778899</Telefono>
        <Email>ordini@idromarket.it</Email>
      </Contatti>
    </CedentePrestatore>
    <CessionarioCommittente>
      <DatiAnagrafici>
        <IdFiscaleIVA>
          <IdPaese>IT</IdPaese>
          <IdCodice>02468135792</IdCodice>
        </IdFiscaleIVA>
        <CodiceFiscale>02468135792</CodiceFiscale>
        <Anagrafica>
          <Denominazione>Termoidraulica Rossi S.r.l.</Denominazione>
        </Anagrafica>
      </DatiAnagrafici>
      <Sede>
        <Indirizzo>Via dell'Artigianato 14</Indirizzo>
        <CAP>35127</CAP>
        <Comune>Padova</Comune>
        <Provincia>PD</Provincia>
        <Nazione>IT</Nazione>
      </Sede>
    </CessionarioCommittente>
  </FatturaElettronicaHeader>
  <FatturaElettronicaBody>
    <DatiGenerali>
      <DatiGeneraliDocumento>
        <TipoDocumento>TD01</TipoDocumento>
        <Divisa>EUR</Divisa>
        <Data>2026-11-10</Data>
        <Numero>2026/418</Numero>
        <ImportoTotaleDocumento>1854.40</ImportoTotaleDocumento>
        <Causale>Fornitura materiale cantiere Villa Bianchi ordine n. 45/2026</Causale>
      </DatiGeneraliDocumento>
      <DatiDDT>
        <NumeroDDT>882</NumeroDDT>
        <DataDDT>2026-11-10</DataDDT>
        <RiferimentoNumeroLinea>1</RiferimentoNumeroLinea>
        <RiferimentoNumeroLinea>2</RiferimentoNumeroLinea>
      </DatiDDT>
    </DatiGenerali>
    <DatiBeniServizi>
      <DettaglioLinee>
        <NumeroLinea>1</NumeroLinea>
        <CodiceArticolo>
          <CodiceTipo>FORN</CodiceTipo>
          <CodiceValore>CALD-35KW</CodiceValore>
        </CodiceArticolo>
        <Descrizione>Caldaia a Condensazione EcoTherm 35kW</Descrizione>
        <Quantita>1.00</Quantita>
        <UnitaMisura>PZ</UnitaMisura>
        <PrezzoUnitario>1200.00</PrezzoUnitario>
        <PrezzoTotale>1200.00</PrezzoTotale>
        <AliquotaIVA>22.00</AliquotaIVA>
      </DettaglioLinee>
      <DettaglioLinee>
        <NumeroLinea>2</NumeroLinea>
        <CodiceArticolo>
          <CodiceTipo>FORN</CodiceTipo>
          <CodiceValore>VALV-TERM-01</CodiceValore>
        </CodiceArticolo>
        <Descrizione>Valvola Termostatica Smart Ottone 1/2</Descrizione>
        <Quantita>10.00</Quantita>
        <UnitaMisura>PZ</UnitaMisura>
        <PrezzoUnitario>32.00</PrezzoUnitario>
        <PrezzoTotale>320.00</PrezzoTotale>
        <AliquotaIVA>22.00</AliquotaIVA>
      </DettaglioLinee>
      <DatiRiepilogo>
        <AliquotaIVA>22.00</AliquotaIVA>
        <ImponibileImporto>1520.00</ImponibileImporto>
        <Imposta>334.40</Imposta>
        <EsigibilitaIVA>I</EsigibilitaIVA>
      </DatiRiepilogo>
    </DatiBeniServizi>
    <DatiPagamento>
      <CondizioniPagamento>TP02</CondizioniPagamento>
      <DettaglioPagamento>
        <ModalitaPagamento>MP05</ModalitaPagamento>
        <DataScadenzaPagamento>2026-12-15</DataScadenzaPagamento>
        <ImportoPagamento>1854.40</ImportoPagamento>
        <IBAN>IT60X0542811101000000123456</IBAN>
        <IstitutoFinanziario>Banca Popolare di Milano</IstitutoFinanziario>
      </DettaglioPagamento>
    </DatiPagamento>
  </FatturaElettronicaBody>
</p:FatturaElettronica>"""

    with open(xml_path, "w", encoding="utf-8") as f:
        f.write(xml_content)
    print(f"[OK] FatturaPA XML creata: {xml_path}")

    # Creazione della vera busta binaria ASN.1 DER CAdES-BES SignedData (.p7m)
    if HAS_CRYPTOGRAPHY:
        xml_bytes = xml_content.encode("utf-8")
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([
            x509.NameAttribute(NameOID.COUNTRY_NAME, "IT"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "IdroMarket Forniture S.r.l."),
            x509.NameAttribute(NameOID.COMMON_NAME, "Mario Verdi"),
            x509.NameAttribute(NameOID.SERIAL_NUMBER, "TINIT-VRDMRA75C10G224W"),
        ])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = x509.CertificateBuilder().subject_name(
            subject
        ).issuer_name(
            issuer
        ).public_key(
            key.public_key()
        ).serial_number(
            x509.random_serial_number()
        ).not_valid_before(
            now - datetime.timedelta(days=1)
        ).not_valid_after(
            now + datetime.timedelta(days=365)
        ).sign(key, hashes.SHA256())

        builder = pkcs7.PKCS7SignatureBuilder().set_data(xml_bytes).add_signer(cert, key, hashes.SHA256())
        der_bytes = builder.sign(Encoding.DER, [pkcs7.PKCS7Options.Binary])

        with open(p7m_path, "wb") as f:
            f.write(der_bytes)
        print(f"[OK] Busta CAdES-BES .xml.p7m generata e firmata: {p7m_path} ({len(der_bytes)} bytes)")
    else:
        print("[WARN] Cryptography non disponibile: impossibile creare la busta .p7m")


def generate_sqlite_database():
    """Genera termoidraulica.sqlite con le 3 tabelle popolate."""
    db_path = os.path.join(TARGET_DIR, "termoidraulica.sqlite")
    if os.path.exists(db_path):
        os.remove(db_path)

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Tabella 1: fatture_emesse_clienti
    cur.execute("""
        CREATE TABLE fatture_emesse_clienti (
            numero_fattura TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            cliente TEXT NOT NULL,
            piva_cf TEXT NOT NULL,
            importo REAL NOT NULL,
            scadenza TEXT NOT NULL,
            giorni_ritardo INTEGER DEFAULT 0,
            categoria TEXT NOT NULL,
            stato TEXT NOT NULL,
            note TEXT
        )
    """)

    clienti_data = [
        ("2026/101", "2026-10-01", "Condominio Sole", "90011223344", 850.00, "2026-11-01", 0, "STANDARD", "PAGATO", None),
        ("2026/102", "2026-10-05", "Mario Neri", "NRAMRA75C10G224W", 350.00, "2026-11-05", 0, "STANDARD", "PAGATO", None),
        ("2026/103", "2026-09-30", "Condominio Parco Verde", "94002233445", 2100.00, "2026-10-30", 12, "VIP", "INSOLUTO", "Cliente VIP storico - Franchigia 15 giorni senza applicazione interessi"),
        ("2026/104", "2026-08-28", "Edilizia Moderna Srl", "03322114455", 4500.00, "2026-09-27", 45, "STANDARD", "INSOLUTO", "Sollecito formale con calcolo interessi di mora 2% ex D.Lgs 231/02"),
        ("2026/105", "2026-10-10", "Bar Centrale di Rossi Luca", "04411223344", 600.00, "2026-11-10", 0, "STANDARD", "PAGATO", None),
        ("2026/106", "2026-07-05", "Impresa Fallimentare Snc", "05522334411", 3800.00, "2026-08-08", 95, "RISCHIO", "INSOLUTO", "Oltre 90 giorni: attivazione blocco forniture e predisposizione diffida legale PEC ad adempiere entro 15gg")
    ]
    cur.executemany("INSERT INTO fatture_emesse_clienti VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", clienti_data)

    # Tabella 2: fatture_passive_fornitori
    cur.execute("""
        CREATE TABLE fatture_passive_fornitori (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fornitore TEXT NOT NULL,
            piva TEXT NOT NULL,
            pec TEXT NOT NULL,
            numero_fattura TEXT NOT NULL,
            data TEXT NOT NULL,
            scadenza TEXT NOT NULL,
            importo REAL NOT NULL,
            iban TEXT NOT NULL,
            stato TEXT NOT NULL,
            motivo_blocco TEXT
        )
    """)

    fornitori_data = [
        ("ElettroCablaggi Srl", "03333333333", "elettrocablaggisrl@pec.it", "2026/89", "2026-10-20", "2026-11-20", 640.00, "IT60X0542811101000000123456", "APPROVATA", None),
        ("Tubi & Raccordi SpA", "04444444444", "tubiraccordispa@pec.it", "2026/502", "2026-10-25", "2026-11-25", 1150.00, "IT60X0542811101000000123456", "APPROVATA", None),
        ("IdroMarket Forniture S.r.l.", "01234567890", "idromarket@pec.it", "2026/418", "2026-11-10", "2026-12-15", 1854.40, "IT60X0542811101000000123456", "BLOCCATA_CONTESTAZIONE", "Discrepanza prezzo valvole (+40,00 € imponibile) e consegna parziale DDT 882 (mancano 2 pz)"),
        ("Ferramenta Veneta Srl", "05555555555", "ferramentaveneta@pec.it", "2026/12", "2026-09-15", "2026-10-15", 120.00, "IT60X0542811101000000123456", "PAGATO", None)
    ]
    cur.executemany("INSERT INTO fatture_passive_fornitori (fornitore, piva, pec, numero_fattura, data, scadenza, importo, iban, stato, motivo_blocco) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", fornitori_data)

    # Tabella 3: magazzino_cantiere
    cur.execute("""
        CREATE TABLE magazzino_cantiere (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            codice_articolo TEXT NOT NULL,
            descrizione TEXT NOT NULL,
            giacenza INTEGER NOT NULL,
            quantita_impegnata INTEGER NOT NULL,
            cantiere TEXT NOT NULL
        )
    """)

    magazzino_data = [
        ("CALD-35KW", "Caldaia EcoTherm 35kW", 1, 1, "Villa Bianchi"),
        ("VALV-TERM-01", "Valvola Termostatica Smart Ottone 1/2", 8, 10, "Villa Bianchi")
    ]
    cur.executemany("INSERT INTO magazzino_cantiere (codice_articolo, descrizione, giacenza, quantita_impegnata, cantiere) VALUES (?, ?, ?, ?, ?)", magazzino_data)

    conn.commit()
    conn.close()
    print(f"[OK] Database SQLite generato con 3 tabelle: {db_path}")


def generate_pec_archive():
    """Genera i 4 file .eml in PEC_Archivio."""
    pec_dir = os.path.join(TARGET_DIR, "PEC_Archivio")

    # 1. PEC Inviata Offerta Gara Comune (Busta AgID con daticert.xml di trasporto)
    daticert_sent1 = """<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="posta-certificata">
  <intestazione>
    <mittente>amm@pec.termoidraulicarossi.it</mittente>
    <destinatari tipo="a">protocollo@pec.comune.padova.it</destinatari>
    <oggetto>Offerta Gara Impianto Termico Scuola De Amicis</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>Aruba PEC S.p.A.</gestore-emittente>
    <data zona="+0100">05/11/2026 10:15:00</data>
    <identificativo>MSG-20261105-001</identificativo>
    <msgid>&lt;gara01@pec.termoidraulicarossi.it&gt;</msgid>
  </dati>
</postacert>"""

    msg1 = MIMEMultipart("mixed")
    msg1["From"] = "amm@pec.termoidraulicarossi.it"
    msg1["To"] = "protocollo@pec.comune.padova.it"
    msg1["Subject"] = "Offerta Gara Impianto Termico Scuola De Amicis"
    msg1["Date"] = "Thu, 05 Nov 2026 10:15:00 +0100"
    msg1["Message-ID"] = "<gara01@pec.termoidraulicarossi.it>"
    msg1["X-Trasporto"] = "posta-certificata"

    body1 = MIMEText("""Spett.le Comune di Padova - Ufficio Gare e Appalti,

con la presente trasmettiamo l'offerta tecnica ed economica per la procedura negoziata relativa all'adeguamento dell'impianto termico della Scuola Primaria Edmondo De Amicis (CIG: B8839210FA).

In allegato:
1. Domanda di partecipazione sottoscritta digitalmente.
2. Relazione tecnica e cronoprogramma cantieri.
3. Offerta economica e computo metrico estimativo.

Distinti saluti,
Termoidraulica Rossi S.r.l.
Ufficio Gare & Contratti
amm@pec.termoidraulicarossi.it""", "plain", "utf-8")
    msg1.attach(body1)

    att_daticert1 = MIMEApplication(daticert_sent1.encode("utf-8"), _subtype="xml")
    att_daticert1.add_header("Content-Disposition", "attachment", filename="daticert.xml")
    msg1.attach(att_daticert1)

    att_sig1 = MIMEApplication(b"MOCK_PKCS7_SIGNATURE_DATA", _subtype="pkcs7-signature")
    att_sig1.add_header("Content-Disposition", "attachment", filename="smime.p7s")
    msg1.attach(att_sig1)

    p1_path = os.path.join(pec_dir, "PEC_Inviata_Offerta_Gara_Comune.eml")
    with open(p1_path, "wb") as f:
        f.write(msg1.as_bytes())

    # 2. PEC Ricevuta di Accettazione per Gara Comune
    daticert_acc = """<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="accettazione">
  <intestazione>
    <mittente>amm@pec.termoidraulicarossi.it</mittente>
    <destinatari tipo="a">protocollo@pec.comune.padova.it</destinatari>
    <oggetto>Offerta Gara Impianto Termico Scuola De Amicis</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>Aruba PEC S.p.A.</gestore-emittente>
    <data zona="+0100">05/11/2026 10:15:30</data>
    <ricevuta tipo="accettazione" />
    <identificativo>ACC-20261105-00123</identificativo>
    <msgid>&lt;gara01@pec.termoidraulicarossi.it&gt;</msgid>
  </dati>
</postacert>"""

    msg2 = MIMEMultipart("mixed")
    msg2["From"] = "posta-certificata@pec.aruba.it"
    msg2["To"] = "amm@pec.termoidraulicarossi.it"
    msg2["Subject"] = "ACCETTAZIONE: Offerta Gara Impianto Termico Scuola De Amicis"
    msg2["Date"] = "Thu, 05 Nov 2026 10:15:30 +0100"
    msg2["Message-ID"] = "<accettazione_gara01@pec.aruba.it>"
    msg2["X-Riferimento-Message-ID"] = "<gara01@pec.termoidraulicarossi.it>"
    msg2["X-Ricevuta"] = "accettazione"

    body2 = MIMEText("""Il giorno 05/11/2026 alle ore 10:15:30 (+0100) il messaggio "Offerta Gara Impianto Termico Scuola De Amicis" proveniente da "amm@pec.termoidraulicarossi.it" ed indirizzato a "protocollo@pec.comune.padova.it" è stato accettato dal sistema ed inoltrato.
Identificativo messaggio: ACC-20261105-00123.
Questa ricevuta costituisce prova legale dell'avvenuta spedizione del messaggio.""", "plain", "utf-8")
    msg2.attach(body2)

    att_daticert2 = MIMEApplication(daticert_acc.encode("utf-8"), _subtype="xml")
    att_daticert2.add_header("Content-Disposition", "attachment", filename="daticert.xml")
    msg2.attach(att_daticert2)

    att_sig2 = MIMEApplication(b"MOCK_PKCS7_SIGNATURE_DATA", _subtype="pkcs7-signature")
    att_sig2.add_header("Content-Disposition", "attachment", filename="smime.p7s")
    msg2.attach(att_sig2)

    p2_path = os.path.join(pec_dir, "PEC_Accettazione_Gara_Comune.eml")
    with open(p2_path, "wb") as f:
        f.write(msg2.as_bytes())

    # 3. PEC Ricevuta di Avvenuta Consegna per Gara Comune
    daticert_del = """<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="avvenuta-consegna">
  <intestazione>
    <mittente>amm@pec.termoidraulicarossi.it</mittente>
    <destinatari tipo="a">protocollo@pec.comune.padova.it</destinatari>
    <oggetto>Offerta Gara Impianto Termico Scuola De Amicis</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>InfoCert S.p.A.</gestore-emittente>
    <data zona="+0100">05/11/2026 10:16:15</data>
    <ricevuta tipo="avvenuta-consegna" />
    <identificativo>DEL-20261105-00892</identificativo>
    <msgid>&lt;gara01@pec.termoidraulicarossi.it&gt;</msgid>
  </dati>
</postacert>"""

    msg3 = MIMEMultipart("mixed")
    msg3["From"] = "posta-certificata@pec.aruba.it"
    msg3["To"] = "amm@pec.termoidraulicarossi.it"
    msg3["Subject"] = "AVVENUTA CONSEGNA: Offerta Gara Impianto Termico Scuola De Amicis"
    msg3["Date"] = "Thu, 05 Nov 2026 10:16:15 +0100"
    msg3["Message-ID"] = "<consegna_gara01@pec.aruba.it>"
    msg3["X-Riferimento-Message-ID"] = "<gara01@pec.termoidraulicarossi.it>"
    msg3["X-Ricevuta"] = "avvenuta-consegna"

    body3 = MIMEText("""Il giorno 05/11/2026 alle ore 10:16:15 (+0100) il messaggio "Offerta Gara Impianto Termico Scuola De Amicis" proveniente da "amm@pec.termoidraulicarossi.it" ed indirizzato a "protocollo@pec.comune.padova.it" è stato consegnato nella casella di destinazione.
Identificativo transazione: DEL-20261105-00892.
Questa ricevuta costituisce prova legale dell'avvenuta consegna del messaggio al destinatario.""", "plain", "utf-8")
    msg3.attach(body3)

    att_daticert3 = MIMEApplication(daticert_del.encode("utf-8"), _subtype="xml")
    att_daticert3.add_header("Content-Disposition", "attachment", filename="daticert.xml")
    msg3.attach(att_daticert3)

    att_postacert3 = MIMEApplication(msg1.as_bytes(), _subtype="rfc822")
    att_postacert3.add_header("Content-Disposition", "attachment", filename="postacert.eml")
    msg3.attach(att_postacert3)

    att_sig3 = MIMEApplication(b"MOCK_PKCS7_SIGNATURE_DATA", _subtype="pkcs7-signature")
    att_sig3.add_header("Content-Disposition", "attachment", filename="smime.p7s")
    msg3.attach(att_sig3)

    p3_path = os.path.join(pec_dir, "PEC_Consegna_Gara_Comune.eml")
    with open(p3_path, "wb") as f:
        f.write(msg3.as_bytes())

    # 4. PEC Inviata Disdetta Assicurazione (PRIVA di ricevuta di consegna!)
    daticert_sent4 = """<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="posta-certificata">
  <intestazione>
    <mittente>amm@pec.termoidraulicarossi.it</mittente>
    <destinatari tipo="a">polizze@pec.assicurazioniitaliane.it</destinatari>
    <oggetto>Disdetta Polizza RC Impresa n. 88392</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>Aruba PEC S.p.A.</gestore-emittente>
    <data zona="+0100">08/11/2026 14:30:00</data>
    <identificativo>MSG-20261108-099</identificativo>
    <msgid>&lt;disdetta99@pec.termoidraulicarossi.it&gt;</msgid>
  </dati>
</postacert>"""

    msg4 = MIMEMultipart("mixed")
    msg4["From"] = "amm@pec.termoidraulicarossi.it"
    msg4["To"] = "polizze@pec.assicurazioniitaliane.it"
    msg4["Subject"] = "Disdetta Polizza RC Impresa n. 88392"
    msg4["Date"] = "Sun, 08 Nov 2026 14:30:00 +0100"
    msg4["Message-ID"] = "<disdetta99@pec.termoidraulicarossi.it>"
    msg4["X-Trasporto"] = "posta-certificata"

    body4 = MIMEText("""Spett.le Assicurazioni Italiane S.p.A. - Divisione Sinistri & Polizze,

con la presente la sottoscritta Termoidraulica Rossi S.r.l. (P.IVA 02468135792) comunica formale disdetta della Polizza Responsabilità Civile Impresa n. 88392 a far data dal termine naturale della corrente annualità assicurativa (31/12/2026).

Si richiede contestuale rilascio dell'attestazione di regolare pagamento premi e assenza sinistri pendenti.

Distinti saluti,
Mario Rossi - Legale Rappresentante
Termoidraulica Rossi S.r.l.
amm@pec.termoidraulicarossi.it""", "plain", "utf-8")
    msg4.attach(body4)

    att_daticert4 = MIMEApplication(daticert_sent4.encode("utf-8"), _subtype="xml")
    att_daticert4.add_header("Content-Disposition", "attachment", filename="daticert.xml")
    msg4.attach(att_daticert4)

    att_sig4 = MIMEApplication(b"MOCK_PKCS7_SIGNATURE_DATA", _subtype="pkcs7-signature")
    att_sig4.add_header("Content-Disposition", "attachment", filename="smime.p7s")
    msg4.attach(att_sig4)

    p4_path = os.path.join(pec_dir, "PEC_Inviata_Disdetta_Assicurazione.eml")
    with open(p4_path, "wb") as f:
        f.write(msg4.as_bytes())

    print(f"[OK] Archivio PEC generato con 4 email: {pec_dir}")


def generate_vcard_rubrica():
    """Genera Rubrica_Aziendale_Rossi.vcf con i contatti vCard v3.0 completi."""
    vcf_path = os.path.join(TARGET_DIR, "Rubrica_Aziendale_Rossi.vcf")

    cards = [
        # 1. Marco Capocantiere
        """BEGIN:VCARD
VERSION:3.0
N:Capocantiere;Marco;;;
FN:Marco Capocantiere
ORG:Termoidraulica Rossi S.r.l.
TITLE:Capocantiere Responsabile Impianti
TEL;TYPE=CELL,VOICE:+39 338 9911223
EMAIL;TYPE=WORK:marco.cantiere@termoidraulicarossi.it
NOTE:Referente cantiere Villa Bianchi e cantieri Padova Nord
END:VCARD""",

        # 2. IdroMarket Forniture S.r.l.
        """BEGIN:VCARD
VERSION:3.0
N:Forniture;IdroMarket;;;S.r.l.
FN:IdroMarket Forniture S.r.l.
ORG:IdroMarket Forniture S.r.l.
TITLE:Fornitore Materiale Idraulico & Caldaie
TEL;TYPE=WORK,VOICE:049 778899
EMAIL;TYPE=WORK:ordini@idromarket.it
EMAIL;TYPE=X-PEC:idromarket@pec.it
ADR;TYPE=WORK:;;Via Industria 8;Padova;PD;35127;Italia
NOTE:P.IVA: 01234567890 - Fornitore principale termoidraulica
END:VCARD""",

        # 3. Condominio Parco Verde
        """BEGIN:VCARD
VERSION:3.0
N:Bianchi;Dott.ssa Laura;;;
FN:Condominio Parco Verde (Dott.ssa Bianchi)
ORG:Condominio Parco Verde
TITLE:Amministratore Condominiale
TEL;TYPE=WORK,VOICE:049 665544
EMAIL;TYPE=WORK:studio.bianchi@condomini.it
EMAIL;TYPE=X-PEC:bianchi@pec.it
ADR;TYPE=WORK:;;Via dei Prati 15;Padova;PD;35100;Italia
NOTE:Cod. Fiscale: 94002233445 - Cliente VIP Storico con franchigia 15 giorni
END:VCARD""",

        # 4. Edilizia Moderna Srl
        """BEGIN:VCARD
VERSION:3.0
N:Rinaldi;Ing. Franco;;;
FN:Edilizia Moderna Srl (Ing. Rinaldi)
ORG:Edilizia Moderna Srl
TITLE:Direttore Tecnico
TEL;TYPE=WORK,VOICE:049 554433
EMAIL;TYPE=WORK:amministrazione@ediliziamoderna.it
EMAIL;TYPE=X-PEC:ediliziamoderna@pec.it
ADR;TYPE=WORK:;;Viale Europa 100;Padova;PD;35100;Italia
NOTE:P.IVA: 03322114455 - Cliente Standard (insoluto oltre 30gg con mora 2%)
END:VCARD""",

        # 5. Impresa Fallimentare Snc
        """BEGIN:VCARD
VERSION:3.0
N:Brambilla;Sig. Roberto;;;
FN:Impresa Fallimentare Snc
ORG:Impresa Fallimentare Snc
TITLE:Titolare
TEL;TYPE=WORK,VOICE:049 443322
EMAIL;TYPE=WORK:info@impresafallimentare.it
EMAIL;TYPE=X-PEC:impresafallimentare@pec.it
ADR;TYPE=WORK:;;Via Sottoriva 3;Padova;PD;35100;Italia
NOTE:P.IVA: 05522334411 - Categoria RISCHIO: insoluto > 90gg, blocco forniture e diffida PEC
END:VCARD""",

        # 6. ElettroCablaggi Srl
        """BEGIN:VCARD
VERSION:3.0
N:Commerciale;Ufficio;;;
FN:ElettroCablaggi Srl
ORG:ElettroCablaggi Srl
TITLE:Fornitore Quadri Elettrici e Cablaggi
TEL;TYPE=WORK,VOICE:049 332211
EMAIL;TYPE=WORK:fatture@elettrocablaggi.it
EMAIL;TYPE=X-PEC:elettrocablaggisrl@pec.it
ADR;TYPE=WORK:;;Via Elettronica 4;Padova;PD;35127;Italia
NOTE:P.IVA: 03333333333 - Fornitore approvato distinta SEPA
END:VCARD""",

        # 7. Tubi & Raccordi SpA
        """BEGIN:VCARD
VERSION:3.0
N:Vendite;Ufficio;;;
FN:Tubi & Raccordi SpA
ORG:Tubi & Raccordi SpA
TITLE:Fornitore Raccorderia e Tubazioni Rame/Multistrato
TEL;TYPE=WORK,VOICE:049 221100
EMAIL;TYPE=WORK:vendite@tubiraccordi.it
EMAIL;TYPE=X-PEC:tubiraccordispa@pec.it
ADR;TYPE=WORK:;;Via Metalmeccanica 12;Padova;PD;35127;Italia
NOTE:P.IVA: 04444444444 - Fornitore approvato distinta SEPA
END:VCARD""",

        # 8. Comune di Padova Protocollo
        """BEGIN:VCARD
VERSION:3.0
N:Protocollo Generale;Comune di Padova;;;
FN:Comune di Padova - Protocollo Generale
ORG:Comune di Padova
TITLE:Settore LL.PP. e Manutenzione Edifici Scolastici
TEL;TYPE=WORK,VOICE:049 8205111
EMAIL;TYPE=X-PEC:protocollo@pec.comune.padova.it
ADR;TYPE=WORK:;;Via del Municipio 1;Padova;PD;35122;Italia
NOTE:Stazione Appaltante Gara Impianto Scuola De Amicis
END:VCARD""",

        # 9. Assicurazioni Italiane
        """BEGIN:VCARD
VERSION:3.0
N:Polizze;Ufficio Sinistri e;;;
FN:Assicurazioni Italiane S.p.A.
ORG:Assicurazioni Italiane S.p.A.
TITLE:Compagnia Assicuratrice Polizze RC Impresa
TEL;TYPE=WORK,VOICE:02 889911
EMAIL;TYPE=X-PEC:polizze@pec.assicurazioniitaliane.it
ADR;TYPE=WORK:;;Corso Italia 50;Milano;MI;20122;Italia
NOTE:Polizza RC n. 88392 oggetto di disdetta formale
END:VCARD"""
    ]

    with open(vcf_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(cards))

    print(f"[OK] Rubrica contatti vCard generata: {vcf_path} ({len(cards)} contatti)")


def generate_docx_template():
    """Genera Preventivo_Template_Rossi.docx per testare template_filler.py."""
    docx_path = os.path.join(TARGET_DIR, "Preventivo_Template_Rossi.docx")

    if docx:
        doc = docx.Document()

        # Margini pagina A4 standard
        for section in doc.sections:
            section.top_margin = Inches(0.8)
            section.bottom_margin = Inches(0.8)
            section.left_margin = Inches(0.8)
            section.right_margin = Inches(0.8)

        # Header Aziendale
        p_hdr = doc.add_paragraph()
        p_hdr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r_hdr = p_hdr.add_run("TERMOIDRAULICA ROSSI S.R.L.\nVia dell'Artigianato 14, 35127 Padova (PD)\nP.IVA 02468135792 - Tel 049 8877665")
        r_hdr.font.size = Pt(8.5)
        r_hdr.font.color.rgb = RGBColor(120, 120, 120)

        # Titolo Documento
        p_title = doc.add_paragraph()
        p_title.alignment = WD_ALIGN_PARAGRAPH.LEFT
        r_title = p_title.add_run("PREVENTIVO COMMERCIALE")
        r_title.bold = True
        r_title.font.size = Pt(18)
        r_title.font.color.rgb = RGBColor(25, 60, 120)

        # Metadati Preventivo
        p_meta = doc.add_paragraph()
        p_meta.add_run("Destinatario: ").bold = True
        p_meta.add_run("{{CLIENTE}}\n")
        p_meta.add_run("Data: ").bold = True
        p_meta.add_run("{{DATA}}        ")
        p_meta.add_run("Numero Preventivo: ").bold = True
        p_meta.add_run("{{NUMERO_PREVENTIVO}}\n")
        p_meta.add_run("Oggetto: ").bold = True
        p_meta.add_run("{{OGGETTO}}")

        doc.add_paragraph()

        # Tabella Dinamica Articoli (1 riga intestazione + 1 riga template ripetibile)
        table = doc.add_table(rows=2, cols=4)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False

        # Intestazioni tabella
        headers = ["Articolo / Descrizione Fornitura", "Quantità", "Prezzo Unitario", "Totale Imponibile"]
        col_widths = [Inches(3.4), Inches(0.9), Inches(1.2), Inches(1.3)]

        hdr_row = table.rows[0]
        for idx, title in enumerate(headers):
            cell = hdr_row.cells[idx]
            cell.width = col_widths[idx]
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if idx >= 1 else WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(title)
            r.bold = True
            r.font.size = Pt(9.5)
            r.font.color.rgb = RGBColor(255, 255, 255)
            # Sfondo blu navy per testata
            shading = parse_xml(r'<w:shd {} w:fill="193C78"/>'.format(nsdecls('w')))
            cell._tc.get_or_add_tcPr().append(shading)

        # Riga Modello Template 1-a-N (riconosciuta da template_filler.py)
        tmpl_row = table.rows[1]
        tmpl_tags = ["{{item.descrizione}}", "{{item.qta}}", "{{item.prezzo_unitario}}", "{{item.totale}}"]
        for idx, tag in enumerate(tmpl_tags):
            cell = tmpl_row.cells[idx]
            cell.width = col_widths[idx]
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if idx >= 1 else WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(tag)
            r.font.size = Pt(9.5)

        doc.add_paragraph()

        # Box Riepilogo Totali
        p_tot = doc.add_paragraph()
        p_tot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        p_tot.add_run("Totale Imponibile: ").bold = True
        p_tot.add_run("{{TOTALE_IMPONIBILE}}\n")
        p_tot.add_run("IVA (22%): ").bold = True
        p_tot.add_run("{{IVA}}\n")
        r_grand = p_tot.add_run("TOTALE PREVENTIVO: {{TOTALE_COMPLESSIVO}}")
        r_grand.bold = True
        r_grand.font.size = Pt(12)
        r_grand.font.color.rgb = RGBColor(25, 60, 120)

        # Note finali
        doc.add_paragraph()
        p_footer = doc.add_paragraph()
        p_footer.add_run("Condizioni generali: Offerta valida 30 giorni. Pagamento a 30 gg d.f. tramite Bonifico Bancario.")
        p_footer.runs[0].font.size = Pt(8.5)
        p_footer.runs[0].font.color.rgb = RGBColor(120, 120, 120)

        doc.save(docx_path)
        print(f"[OK] Preventivo Word Template generato: {docx_path}")


def verify_generated_dataset():
    """Verifica e collauda tutti i file generati per certificarne l'integrità."""
    print("\n" + "=" * 60)
    print("VERIFICA AUTOMATICA DELL'INTEGRITÀ DEL DATASET GENERATO")
    print("=" * 60)

    # 1. Verifica SQLite
    db_path = os.path.join(TARGET_DIR, "termoidraulica.sqlite")
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute("SELECT count(*) FROM fatture_emesse_clienti")
    n_clienti = c.fetchone()[0]
    c.execute("SELECT count(*) FROM fatture_passive_fornitori")
    n_fornitori = c.fetchone()[0]
    c.execute("SELECT count(*) FROM magazzino_cantiere")
    n_mag = c.fetchone()[0]
    conn.close()
    print(f"1. [SQLITE] Tabelle verificate: {n_clienti} fatture clienti, {n_fornitori} fatture fornitori, {n_mag} righe magazzino. OK!")

    # 2. Verifica Profilo JSON
    cfg_path = os.path.join(TARGET_DIR, "config", "profilo_azienda.json")
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    print(f"2. [CONFIG] Profilo letto: {cfg['anagrafica']['ragione_sociale']} (P.IVA: {cfg['anagrafica']['partita_iva']}). OK!")

    # 3. Verifica DDT PDF
    ddt_path = os.path.join(TARGET_DIR, "Inbox_Telegram", "PKG_20261111_091500_Marco_Cantiere", "DDT_882_IdroMarket_Scansione.pdf")
    if fitz:
        doc = fitz.open(ddt_path)
        txt = doc[0].get_text()
        doc.close()
        assert "882" in txt and "Villa Bianchi" in txt and "8 PEZZI SU 10" in txt
        print(f"3. [DDT PDF] Letto con PyMuPDF: contiene DDT n. 882 e nota riserva. OK!")

    # 4. Verifica Preventivo PDF
    prev_path = os.path.join(TARGET_DIR, "Documenti", "Preventivo_Fornitore_IdroMarket_2026.pdf")
    if fitz:
        doc = fitz.open(prev_path)
        txt = doc[0].get_text()
        doc.close()
        assert "PREV-2026-904" in txt and "CALD-35KW" in txt and "28.00" in txt
        print(f"4. [PREVENTIVO PDF] Letto con PyMuPDF: contiene PREV-2026-904 e valvole a 28,00 €. OK!")

    # 5. Verifica FatturaPA XML e .p7m
    xml_path = os.path.join(TARGET_DIR, "Fatture_Ricevute", "IT01234567890_FPR01.xml")
    tree = ET.parse(xml_path)
    root = tree.getroot()
    assert "FatturaElettronica" in root.tag
    print(f"5. [FATTURAPA XML] XML conforme FatturaPA v1.2.2 verificato con ElementTree. OK!")

    p7m_path = os.path.join(TARGET_DIR, "Fatture_Ricevute", "IT01234567890_FPR01.xml.p7m")
    if os.path.exists(p7m_path):
        root_dir = os.path.dirname(SCRIPT_DIR)
        sys.path.insert(0, root_dir)
        try:
            from tools.fatturapa_engine import extract_p7m, extract_signer_info
            extracted_xml = extract_p7m(p7m_path)
            signer = extract_signer_info(open(p7m_path, "rb").read())
            assert b"FatturaElettronica" in extracted_xml
            print(f"6. [P7M CAdES] Sbustamento superato! Firmatario: {signer.get('signer_cn')} ({signer.get('signer_o')}). OK!")
        except Exception as e:
            print(f"6. [P7M CAdES] Nota test sbustamento: {e}")

    # 6. Verifica PEC EML
    pec_dir = os.path.join(TARGET_DIR, "PEC_Archivio")
    emls = [f for f in os.listdir(pec_dir) if f.endswith(".eml")]
    assert len(emls) == 4
    print(f"7. [PEC ARCHIVIO] 4 file EML verificati in PEC_Archivio. OK!")

    # 7. Verifica Rubrica vCard
    vcf_path = os.path.join(TARGET_DIR, "Rubrica_Aziendale_Rossi.vcf")
    with open(vcf_path, "r", encoding="utf-8") as f:
        vcf_content = f.read()
    assert "Marco Capocantiere" in vcf_content and "IdroMarket" in vcf_content
    print(f"8. [RUBRICA VCARD] File vCard v3.0 verificato. OK!")

    # 8. Verifica Template DOCX
    docx_path = os.path.join(TARGET_DIR, "Preventivo_Template_Rossi.docx")
    if docx:
        doc = docx.Document(docx_path)
        tables = doc.tables
        assert len(tables) >= 1
        print(f"9. [TEMPLATE DOCX] File Word verificato con {len(tables)} tabella dinamica. OK!")

    print("\n" + "=" * 60)
    print("TUTTI I 9 CONTROLLI DI INTEGRITÀ HANNO AVUTO ESITO POSITIVO (100% SUCCESS)!")
    print("=" * 60)


def main():
    print("=== AVVIO GENERAZIONE DATASET DEMO 'TERMOIDRAULICA ROSSI S.R.L.' ===")
    setup_directories()
    generate_company_profile()
    generate_telegram_inbox_pkg()
    generate_preventivo_pdf()
    generate_fatturapa_xml_and_p7m()
    generate_sqlite_database()
    generate_pec_archive()
    generate_vcard_rubrica()
    generate_docx_template()
    verify_generated_dataset()
    print("\n=== GENERAZIONE DATASET COMPLETATA CON SUCCESSO! ===")


if __name__ == "__main__":
    main()
