#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/sepa_validators.py - Motore di Validazione Fiscale & Generatore SEPA pain.001.001.03

Caratteristiche:
1. validate_iban: Standard ISO 13616 e ISO 7064 Modulo 97.
   Per IBAN italiani (prefisso IT), controllo obbligatorio del carattere di controllo CIN ABI
   mediante tabella ufficiale dei pesi/valori pari e dispari dei 22 caratteri alfanumerici del BBAN.
2. validate_partita_iva: Algoritmo ufficiale del Ministero delle Finanze
   (Luhn variante italiana, matricola a 7 cifre, ufficio IVA a 3 cifre, carattere di controllo).
3. validate_codice_fiscale: Validazione completa per persone fisiche (16 caratteri alfanumerici,
   tabella pesi pari/dispari Agenzia delle Entrate, gestione omocodia ufficiale L..V) e persone giuridiche (11 cifre).
4. generate_sepa_pain001: Generatore conforme a ISO 20022 pain.001.001.03 (CustomerCreditTransferInitiationV03).
   BLOCCANTE SALVAVITA: rifiuta la generazione se un qualsiasi IBAN è invalido o importo <= 0.
   Calcolo esatto con decimal.Decimal di CtrlSum e NbOfTxs con ID univoci EndToEndId e MsgId.
5. inspect_sepa_pain001: Parsing e ispezione completa XML pain.001 con verifica quadratura CtrlSum e audit IBAN.
6. CLI autonoma per validazioni, generazione e ispezione.
"""

import sys
import os
import re
import json
import uuid
import datetime
from decimal import Decimal, ROUND_HALF_UP
import xml.etree.ElementTree as ET
from typing import Dict, Any, List, Optional, Union

# Configurazione UTF-8 per console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


# ==============================================================================
# TABELLE E COSTANTI UFFICIALI PER IBAN E CIN ITALIANO (ABI)
# ==============================================================================

# Valori dispari per il calcolo del CIN ABI (BBAN italiano: posizioni 1, 3, 5... 1-based)
ABI_CIN_ODD: Dict[str, int] = {
    '0': 1,  '1': 0,  '2': 5,  '3': 7,  '4': 9,  '5': 13, '6': 15, '7': 17, '8': 19, '9': 21,
    'A': 1,  'B': 0,  'C': 5,  'D': 7,  'E': 9,  'F': 13, 'G': 15, 'H': 17, 'I': 19, 'J': 21,
    'K': 2,  'L': 4,  'M': 18, 'N': 20, 'O': 11, 'P': 3,  'Q': 6,  'R': 8,  'S': 12, 'T': 14,
    'U': 16, 'V': 10, 'W': 22, 'X': 25, 'Y': 24, 'Z': 23
}

# Valori pari per il calcolo del CIN ABI (BBAN italiano: posizioni 2, 4, 6... 1-based)
ABI_CIN_EVEN: Dict[str, int] = {
    '0': 0,  '1': 1,  '2': 2,  '3': 3,  '4': 4,  '5': 5,  '6': 6,  '7': 7,  '8': 8,  '9': 9,
    'A': 0,  'B': 1,  'C': 2,  'D': 3,  'E': 4,  'F': 5,  'G': 6,  'H': 7,  'I': 8,  'J': 9,
    'K': 10, 'L': 11, 'M': 12, 'N': 13, 'O': 14, 'P': 15, 'Q': 16, 'R': 17, 'S': 18, 'T': 19,
    'U': 20, 'V': 21, 'W': 22, 'X': 23, 'Y': 24, 'Z': 25
}

# Lunghezze standard IBAN per i principali paesi SEPA ed europei
IBAN_LENGTHS: Dict[str, int] = {
    'AL': 28, 'AD': 24, 'AT': 20, 'AZ': 28, 'BE': 16, 'BA': 20, 'BG': 22, 'HR': 21,
    'CY': 28, 'CZ': 24, 'DK': 18, 'EE': 20, 'FO': 18, 'FI': 18, 'FR': 27, 'GE': 22,
    'DE': 22, 'GI': 23, 'GR': 27, 'GL': 18, 'HU': 28, 'IS': 26, 'IE': 22, 'IL': 23,
    'IT': 27, 'JO': 30, 'KZ': 20, 'KW': 30, 'LV': 21, 'LB': 28, 'LI': 21, 'LT': 20,
    'LU': 20, 'MK': 19, 'MT': 31, 'MR': 27, 'MU': 30, 'MC': 27, 'MD': 24, 'ME': 22,
    'NL': 18, 'NO': 15, 'PK': 24, 'PS': 29, 'PL': 28, 'PT': 25, 'RO': 24, 'SM': 27,
    'SA': 24, 'RS': 22, 'SK': 24, 'SI': 19, 'ES': 24, 'SE': 24, 'CH': 21, 'TN': 24,
    'TR': 26, 'AE': 23, 'GB': 22, 'VA': 22, 'VG': 24
}


# ==============================================================================
# TABELLE E COSTANTI UFFICIALI PER CODICE FISCALE
# ==============================================================================

# Valori dispari per il carattere di controllo del Codice Fiscale (posizioni 1, 3, 5... 1-based)
CF_ODD_WEIGHTS: Dict[str, int] = {
    '0': 1,  '1': 0,  '2': 5,  '3': 7,  '4': 9,  '5': 13, '6': 15, '7': 17, '8': 19, '9': 21,
    'A': 1,  'B': 0,  'C': 5,  'D': 7,  'E': 9,  'F': 13, 'G': 15, 'H': 17, 'I': 19, 'J': 21,
    'K': 2,  'L': 4,  'M': 18, 'N': 20, 'O': 11, 'P': 3,  'Q': 6,  'R': 8,  'S': 12, 'T': 14,
    'U': 16, 'V': 10, 'W': 22, 'X': 25, 'Y': 24, 'Z': 23
}

# Valori pari per il carattere di controllo del Codice Fiscale (posizioni 2, 4, 6... 1-based)
# Cifre 0..9 -> 0..9, Lettere A..Z -> 0..25 (ord(c) - ord('A'))

# Mappa mesi Codice Fiscale
CF_MONTH_MAP: Dict[str, str] = {
    'A': '01', 'B': '02', 'C': '03', 'D': '04', 'E': '05', 'H': '06',
    'L': '07', 'M': '08', 'P': '09', 'R': '10', 'S': '11', 'T': '12'
}

# Tabella sostituzione omocodia ufficiale Agenzia delle Entrate
# Cifra numerica -> Lettera omocodica
OMOCODIA_NUM_TO_CHAR: Dict[str, str] = {
    '0': 'L', '1': 'M', '2': 'N', '3': 'P', '4': 'Q',
    '5': 'R', '6': 'S', '7': 'T', '8': 'U', '9': 'V'
}
# Lettera omocodica -> Cifra numerica
OMOCODIA_CHAR_TO_NUM: Dict[str, str] = {
    v: k for k, v in OMOCODIA_NUM_TO_CHAR.items()
}
# Indici 0-based delle 7 posizioni numeriche standard nel CF a 16 caratteri:
# Anno (6, 7), Giorno (9, 10), Comune numerico (12, 13, 14)
CF_NUMERIC_INDICES = {6, 7, 9, 10, 12, 13, 14}


# ==============================================================================
# 1. VALIDATORE IBAN E CIN ABI
# ==============================================================================

def validate_iban(iban: str) -> Dict[str, Any]:
    """
    Valida un codice IBAN secondo lo standard internazionale ISO 13616 e ISO 7064 Modulo 97.
    Per gli IBAN italiani (prefisso IT), esegue inoltre il controllo obbligatorio del CIN ABI
    (carattere in 5ª posizione) calcolato sui 22 caratteri del BBAN mediante pesi pari e dispari.
    
    Restituisce un dizionario dettagliato con esito e componenti estratte.
    """
    if not iban or not isinstance(iban, str):
        return {
            "valid": False,
            "iban_normalized": "",
            "country": "",
            "cin_ok": None,
            "mod97_ok": False,
            "error": "IBAN vuoto o non valido"
        }

    # Normalizzazione: rimozione spazi, trattini e conversione in maiuscolo
    clean_iban = re.sub(r'[\s\-]', '', iban).upper()

    if len(clean_iban) < 15 or len(clean_iban) > 34:
        return {
            "valid": False,
            "iban_normalized": clean_iban,
            "country": clean_iban[:2] if len(clean_iban) >= 2 else "",
            "cin_ok": None,
            "mod97_ok": False,
            "error": f"Lunghezza IBAN non conforme ({len(clean_iban)} caratteri, atteso tra 15 e 34)"
        }

    # Verifica formato alfanumerico
    if not re.match(r'^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$', clean_iban):
        return {
            "valid": False,
            "iban_normalized": clean_iban,
            "country": clean_iban[:2],
            "cin_ok": None,
            "mod97_ok": False,
            "error": "Formato sintattico IBAN non conforme"
        }

    country = clean_iban[:2]
    expected_len = IBAN_LENGTHS.get(country)
    if expected_len and len(clean_iban) != expected_len:
        return {
            "valid": False,
            "iban_normalized": clean_iban,
            "country": country,
            "cin_ok": None,
            "mod97_ok": False,
            "error": f"Lunghezza IBAN per paese {country} errata: attesi {expected_len} caratteri, trovati {len(clean_iban)}"
        }

    # Controllo matematico Modulo 97 (ISO 7064)
    # Sposta i primi 4 caratteri in coda e sostituisce A-Z con 10-35
    rearranged = clean_iban[4:] + clean_iban[:4]
    numeric_str = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    mod97_ok = (int(numeric_str) % 97 == 1)

    if not mod97_ok:
        return {
            "valid": False,
            "iban_normalized": clean_iban,
            "country": country,
            "cin_ok": None,
            "mod97_ok": False,
            "error": "Verifica di controllo Modulo 97 fallita (cifre di controllo errate)"
        }

    # Controllo specifico per IBAN Italiano (IT)
    if country == "IT":
        cin = clean_iban[4]
        bban = clean_iban[5:] # 22 caratteri: ABI (5), CAB (5), Conto (12)
        abi = clean_iban[5:10]
        cab = clean_iban[10:15]
        account = clean_iban[15:27]

        # Verifica che ABI e CAB siano numerici
        if not abi.isdigit() or not cab.isdigit():
            return {
                "valid": False,
                "iban_normalized": clean_iban,
                "country": country,
                "cin_ok": False,
                "mod97_ok": True,
                "abi": abi,
                "cab": cab,
                "account": account,
                "cin": cin,
                "error": "Codici ABI o CAB non numerici nell'IBAN italiano"
            }

        # Calcolo del CIN secondo tabella pesi ABI
        # BBAN ha 22 caratteri. Posizioni 1-based: 1 è dispari, 2 è pari...
        # In indici 0-based: i % 2 == 0 è dispari, i % 2 == 1 è pari.
        total_cin = 0
        for i, char in enumerate(bban):
            if i % 2 == 0:  # Posizione dispari (1, 3, 5...)
                if char not in ABI_CIN_ODD:
                    return {
                        "valid": False,
                        "iban_normalized": clean_iban,
                        "country": country,
                        "cin_ok": False,
                        "mod97_ok": True,
                        "error": f"Carattere non valido nel BBAN: {char}"
                    }
                total_cin += ABI_CIN_ODD[char]
            else:  # Posizione pari (2, 4, 6...)
                if char not in ABI_CIN_EVEN:
                    return {
                        "valid": False,
                        "iban_normalized": clean_iban,
                        "country": country,
                        "cin_ok": False,
                        "mod97_ok": True,
                        "error": f"Carattere non valido nel BBAN: {char}"
                    }
                total_cin += ABI_CIN_EVEN[char]

        calculated_cin = chr(65 + (total_cin % 26))
        cin_ok = (calculated_cin == cin)

        if not cin_ok:
            return {
                "valid": False,
                "iban_normalized": clean_iban,
                "country": country,
                "cin_ok": False,
                "mod97_ok": True,
                "abi": abi,
                "cab": cab,
                "account": account,
                "cin": cin,
                "calculated_cin": calculated_cin,
                "error": f"CIN ABI non valido: trovato '{cin}', calcolato '{calculated_cin}'"
            }

        return {
            "valid": True,
            "iban_normalized": clean_iban,
            "country": country,
            "cin_ok": True,
            "mod97_ok": True,
            "abi": abi,
            "cab": cab,
            "account": account,
            "cin": cin,
            "error": None
        }

    # Per altri paesi SEPA / esteri
    return {
        "valid": True,
        "iban_normalized": clean_iban,
        "country": country,
        "cin_ok": None,
        "mod97_ok": True,
        "error": None
    }


# ==============================================================================
# 2. VALIDATORE PARTITA IVA (MINISTERO DELLE FINANZE)
# ==============================================================================

def validate_partita_iva(piva: str) -> Dict[str, Any]:
    """
    Valida una Partita IVA italiana secondo l'algoritmo ufficiale del Ministero delle Finanze:
    - 11 cifre numeriche (con eventuale prefisso IT opzionale)
    - Prime 7 cifre: matricola contribuente (non può essere 0000000)
    - Cifre 8, 9, 10: codice ufficio IVA provinciale (001-100) o identificativo speciale (120, 121 per soggetti non residenti)
    - 11ª cifra: carattere di controllo (variante italiana dell'algoritmo di Luhn)
    """
    if not piva or not isinstance(piva, str):
        return {
            "valid": False,
            "piva_normalized": "",
            "error": "Partita IVA vuota o non valida"
        }

    clean_piva = re.sub(r'[\s\-]', '', piva).upper()
    if clean_piva.startswith("IT"):
        clean_piva = clean_piva[2:]

    if len(clean_piva) != 11 or not clean_piva.isdigit():
        return {
            "valid": False,
            "piva_normalized": clean_piva,
            "error": f"Partita IVA non valida: attese 11 cifre numeriche (trovate {len(clean_piva)})"
        }

    matricola = clean_piva[:7]
    ufficio_iva = clean_piva[7:10]
    check_digit = int(clean_piva[10])

    if matricola == "0000000":
        return {
            "valid": False,
            "piva_normalized": clean_piva,
            "matricola": matricola,
            "ufficio_iva": ufficio_iva,
            "check_digit": check_digit,
            "error": "Matricola non valida: sequenza interamente nulla (0000000)"
        }

    ufficio_int = int(ufficio_iva)
    ufficio_valido = (1 <= ufficio_int <= 100) or (ufficio_int in (120, 121)) or (ufficio_int in (999,))
    # Nota: alcuni codici speciali sono ammessi, emettiamo warning/note se fuori range tradizionale

    # Calcolo cifra di controllo (Luhn variante Ministero Finanze)
    # Somma cifre posizioni dispari (1, 3, 5, 7, 9 -> indici 0, 2, 4, 6, 8)
    s_dispari = sum(int(clean_piva[i]) for i in range(0, 10, 2))

    # Somma cifre posizioni pari moltiplicate per 2 (2, 4, 6, 8, 10 -> indici 1, 3, 5, 7, 9)
    # Se il raddoppio >= 10, si sottrae 9 (es. 6*2=12 -> 12-9=3)
    s_pari = sum(
        int(clean_piva[i]) * 2 if int(clean_piva[i]) * 2 < 10 else int(clean_piva[i]) * 2 - 9
        for i in range(1, 10, 2)
    )

    totale = s_dispari + s_pari
    calculated_check = (10 - (totale % 10)) % 10
    check_digit_ok = (calculated_check == check_digit)

    if not check_digit_ok:
        return {
            "valid": False,
            "piva_normalized": clean_piva,
            "matricola": matricola,
            "ufficio_iva": ufficio_iva,
            "check_digit": check_digit,
            "calculated_check": calculated_check,
            "check_digit_ok": False,
            "error": f"Carattere di controllo P.IVA errato: atteso {calculated_check}, trovato {check_digit}"
        }

    return {
        "valid": True,
        "piva_normalized": clean_piva,
        "matricola": matricola,
        "ufficio_iva": ufficio_iva,
        "ufficio_standard": (1 <= ufficio_int <= 100 or ufficio_int in (120, 121)),
        "check_digit": check_digit,
        "check_digit_ok": True,
        "error": None
    }


# ==============================================================================
# 3. VALIDATORE CODICE FISCALE (AGENZIA DELLE ENTRATE & OMOCODIA)
# ==============================================================================

def validate_codice_fiscale(cf: str) -> Dict[str, Any]:
    """
    Valida un Codice Fiscale italiano:
    - 11 cifre numeriche: persone giuridiche, società o enti (valida tramite algoritmo P.IVA)
    - 16 caratteri alfanumerici: persone fisiche, verifica struttura, carattere di controllo
      secondo pesi pari/dispari dell'Agenzia delle Entrate e gestione omocodia ufficiale.
    """
    if not cf or not isinstance(cf, str):
        return {
            "valid": False,
            "cf_normalized": "",
            "error": "Codice Fiscale vuoto o non valido"
        }

    clean_cf = re.sub(r'[\s\-]', '', cf).upper()

    # Caso A: Codice Fiscale numerico a 11 cifre (persone giuridiche / P.IVA)
    if clean_cf.isdigit():
        if len(clean_cf) != 11:
            return {
                "valid": False,
                "cf_normalized": clean_cf,
                "type": "NUMERIC_PIVA",
                "error": f"Codice Fiscale numerico deve avere esattamente 11 cifre (trovate {len(clean_cf)})"
            }
        piva_res = validate_partita_iva(clean_cf)
        piva_res["type"] = "NUMERIC_PIVA"
        piva_res["cf_normalized"] = clean_cf
        return piva_res

    # Caso B: Codice Fiscale alfanumerico a 16 caratteri
    if len(clean_cf) != 16:
        return {
            "valid": False,
            "cf_normalized": clean_cf,
            "type": "ALPHANUMERIC_16",
            "error": f"Codice Fiscale alfanumerico deve avere esattamente 16 caratteri (trovati {len(clean_cf)})"
        }

    if not re.match(r'^[A-Z0-9]{16}$', clean_cf):
        return {
            "valid": False,
            "cf_normalized": clean_cf,
            "type": "ALPHANUMERIC_16",
            "error": "Codice Fiscale contiene caratteri non ammessi"
        }

    # Calcolo del carattere di controllo (16° carattere, indice 15)
    # Primi 15 caratteri: posizioni dispari (1, 3, 5, 7, 9, 11, 13, 15 -> indici 0, 2, 4...)
    # posizioni pari (2, 4, 6, 8, 10, 12, 14 -> indici 1, 3, 5...)
    total_cf = 0
    for i in range(15):
        char = clean_cf[i]
        if i % 2 == 0:  # Posizione dispari (1-based: 1, 3, 5...)
            if char not in CF_ODD_WEIGHTS:
                return {
                    "valid": False,
                    "cf_normalized": clean_cf,
                    "type": "ALPHANUMERIC_16",
                    "error": f"Carattere non valido in posizione dispari {i+1}: {char}"
                }
            total_cf += CF_ODD_WEIGHTS[char]
        else:  # Posizione pari (1-based: 2, 4, 6...)
            if char.isdigit():
                total_cf += int(char)
            elif char.isalpha():
                total_cf += (ord(char) - ord('A'))
            else:
                return {
                    "valid": False,
                    "cf_normalized": clean_cf,
                    "type": "ALPHANUMERIC_16",
                    "error": f"Carattere non valido in posizione pari {i+1}: {char}"
                }

    calculated_check = chr(ord('A') + (total_cf % 26))
    given_check = clean_cf[15]
    check_digit_ok = (calculated_check == given_check)

    if not check_digit_ok:
        return {
            "valid": False,
            "cf_normalized": clean_cf,
            "type": "ALPHANUMERIC_16",
            "check_digit": given_check,
            "calculated_check": calculated_check,
            "check_digit_ok": False,
            "error": f"Carattere di controllo del Codice Fiscale errato: atteso '{calculated_check}', trovato '{given_check}'"
        }

    # Analisi struttura, estrazione dati anagrafici e verifica omocodia
    omocodia_detected = False
    decoded_chars = list(clean_cf)

    for idx in CF_NUMERIC_INDICES:
        ch = clean_cf[idx]
        if ch in OMOCODIA_CHAR_TO_NUM:
            # Lettera usata al posto di cifra per omocodia
            decoded_chars[idx] = OMOCODIA_CHAR_TO_NUM[ch]
            omocodia_detected = True
        elif not ch.isdigit():
            # In posizione numerica c'è una lettera non omocodica valida
            return {
                "valid": False,
                "cf_normalized": clean_cf,
                "type": "ALPHANUMERIC_16",
                "check_digit_ok": True,
                "error": f"Carattere '{ch}' in posizione {idx+1} non è una cifra né un carattere di omocodia ammesso"
            }

    decoded_cf = "".join(decoded_chars)

    # Estrazione anagrafica di base
    cognome_code = decoded_cf[:3]
    nome_code = decoded_cf[3:6]
    birth_year = decoded_cf[6:8]
    birth_month_code = decoded_cf[8]
    birth_day_raw = int(decoded_cf[9:11])
    comune_belfiore = decoded_cf[11:15]

    # Verifica mese
    if birth_month_code not in CF_MONTH_MAP:
        return {
            "valid": False,
            "cf_normalized": clean_cf,
            "type": "ALPHANUMERIC_16",
            "check_digit_ok": True,
            "error": f"Codice mese non valido: '{birth_month_code}'"
        }
    birth_month = CF_MONTH_MAP[birth_month_code]

    # Verifica giorno e sesso
    if 1 <= birth_day_raw <= 31:
        gender = "M"
        birth_day = birth_day_raw
    elif 41 <= birth_day_raw <= 71:
        gender = "F"
        birth_day = birth_day_raw - 40
    else:
        return {
            "valid": False,
            "cf_normalized": clean_cf,
            "type": "ALPHANUMERIC_16",
            "check_digit_ok": True,
            "error": f"Giorno di nascita non plausibile ({birth_day_raw})"
        }

    return {
        "valid": True,
        "type": "ALPHANUMERIC_16",
        "cf_normalized": clean_cf,
        "cf_deomocoded": decoded_cf if omocodia_detected else clean_cf,
        "omocodia_detected": omocodia_detected,
        "check_digit": given_check,
        "check_digit_ok": True,
        "gender": gender,
        "birth_year": birth_year,
        "birth_month": birth_month,
        "birth_day": birth_day,
        "comune_belfiore": comune_belfiore,
        "error": None
    }


# ==============================================================================
# 4. GENERATORE SEPA PAIN.001.001.03 (ISO 20022 CREDIT TRANSFER)
# ==============================================================================

def generate_sepa_pain001(
    payload: Dict[str, Any],
    out_xml_path: Optional[str] = None,
    allow_warnings: bool = False
) -> str:
    """
    Genera un file XML conforme allo standard ISO 20022 pain.001.001.03
    (CustomerCreditTransferInitiationV03) per l'invio di bonifici SEPA bancari.
    
    BLOCCANTE SALVAVITA:
    - Rifiuta tassativamente la generazione sollevando ValueError se l'IBAN ordinante
      o qualsiasi IBAN beneficiario è formalmente non valido.
    - Rifiuta la generazione se gli importi sono <= 0 o non ci sono transazioni.
    - Calcola con precisione Decimal la somma di controllo CtrlSum e il conteggio NbOfTxs.
    
    Se out_xml_path è specificato, salva il file con backup transazionale .bak in caso di sovrascrittura.
    Restituisce la stringa XML completa in UTF-8.
    """
    if not payload or not isinstance(payload, dict):
        raise ValueError("BLOCCO SALVAVITA SEPA: Payload vuoto o non valido")

    # 1. Dati Ordinante / Debitore
    debtor_name = payload.get("debtor_name") or payload.get("ordinante_nome")
    debtor_iban = payload.get("debtor_iban") or payload.get("ordinante_iban")
    debtor_bic = payload.get("debtor_bic") or payload.get("ordinante_bic")
    initg_party = payload.get("initg_party_name") or debtor_name or "BackOffice User"
    
    if not debtor_name or not debtor_iban:
        raise ValueError("BLOCCO SALVAVITA SEPA: 'debtor_name' e 'debtor_iban' dell'ordinante sono obbligatori")

    # Verifica IBAN debitore
    debtor_iban_val = validate_iban(debtor_iban)
    if not debtor_iban_val["valid"]:
        if not allow_warnings:
            raise ValueError(f"BLOCCO SALVAVITA SEPA: IBAN debitore non valido ({debtor_iban}): {debtor_iban_val.get('error')}")

    clean_debtor_iban = debtor_iban_val.get("iban_normalized") or re.sub(r'[\s\-]', '', debtor_iban).upper()

    # 2. Lista Transazioni
    txs = payload.get("transactions") or payload.get("payments") or payload.get("bonifici") or []
    if not isinstance(txs, list) or len(txs) == 0:
        raise ValueError("BLOCCO SALVAVITA SEPA: La lista delle transazioni ('transactions') non può essere vuota")

    # 3. Validazione Transazioni e Calcolo Matematico Somma di Controllo
    ctrl_sum = Decimal("0.00")
    validated_transactions: List[Dict[str, Any]] = []

    for idx, tx in enumerate(txs):
        creditor_name = tx.get("creditor_name") or tx.get("beneficiario_nome")
        creditor_iban = tx.get("creditor_iban") or tx.get("beneficiario_iban")
        creditor_bic = tx.get("creditor_bic") or tx.get("beneficiario_bic")
        amount_raw = tx.get("amount") if tx.get("amount") is not None else tx.get("importo")
        remittance = tx.get("remittance_info") or tx.get("causale") or f"Pagamento bonifico rif. {idx+1}"
        end_to_end_id = tx.get("end_to_end_id") or tx.get("rif_e2e") or f"E2E-{datetime.date.today().strftime('%Y%m%d')}-{idx+1:04d}"

        if not creditor_name or not creditor_iban:
            raise ValueError(f"BLOCCO SALVAVITA SEPA: Creditore riga {idx+1} privo di nome o IBAN")

        # Verifica IBAN creditore
        cred_iban_val = validate_iban(creditor_iban)
        if not cred_iban_val["valid"]:
            if not allow_warnings:
                raise ValueError(
                    f"BLOCCO SALVAVITA SEPA: IBAN creditore non valido per '{creditor_name}' ({creditor_iban}): {cred_iban_val.get('error')}"
                )

        clean_cred_iban = cred_iban_val.get("iban_normalized") or re.sub(r'[\s\-]', '', creditor_iban).upper()

        # Validazione importo con Decimal
        try:
            amt_dec = Decimal(str(amount_raw)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except Exception as e:
            raise ValueError(f"BLOCCO SALVAVITA SEPA: Importo non numerico riga {idx+1} ({amount_raw}): {e}")

        if amt_dec <= Decimal("0.00"):
            raise ValueError(f"BLOCCO SALVAVITA SEPA: Importo non positivo ({amt_dec}) per creditore '{creditor_name}'")

        ctrl_sum += amt_dec

        validated_transactions.append({
            "creditor_name": creditor_name,
            "creditor_iban": clean_cred_iban,
            "creditor_bic": creditor_bic,
            "amount": amt_dec,
            "currency": tx.get("currency", "EUR"),
            "remittance_info": remittance,
            "end_to_end_id": end_to_end_id
        })

    nb_of_txs = len(validated_transactions)
    ctrl_sum_str = f"{ctrl_sum:.2f}"

    # Metadati generali
    now_iso = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    reqd_exctn_dt = payload.get("reqd_execution_date") or payload.get("data_esecuzione") or today_str
    
    unique_suffix = uuid.uuid4().hex[:6].upper()
    msg_id = payload.get("msg_id") or f"MSG-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}-{unique_suffix}"
    pmt_inf_id = payload.get("pmt_inf_id") or f"PMT-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}-{unique_suffix}"

    # 4. Generazione XML ISO 20022 pain.001.001.03
    # Usiamo template XML strutturato ad alta leggibilità conforme alle specifiche SEPA EPC
    xml_lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.03" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">',
        '  <CstmrCdtTrfInitn>',
        '    <GrpHdr>',
        f'      <MsgId>{msg_id}</MsgId>',
        f'      <CreDtTm>{now_iso}</CreDtTm>',
        f'      <NbOfTxs>{nb_of_txs}</NbOfTxs>',
        f'      <CtrlSum>{ctrl_sum_str}</CtrlSum>',
        '      <InitgPty>',
        f'        <Nm>{_xml_escape(initg_party)}</Nm>',
        '      </InitgPty>',
        '    </GrpHdr>',
        '    <PmtInf>',
        f'      <PmtInfId>{pmt_inf_id}</PmtInfId>',
        '      <PmtMtd>TRF</PmtMtd>',
        '      <BtchBookg>true</BtchBookg>',
        f'      <NbOfTxs>{nb_of_txs}</NbOfTxs>',
        f'      <CtrlSum>{ctrl_sum_str}</CtrlSum>',
        '      <PmtTpInf>',
        '        <SvcLvl>',
        '          <Cd>SEPA</Cd>',
        '        </SvcLvl>',
        '      </PmtTpInf>',
        f'      <ReqdExctnDt>{reqd_exctn_dt}</ReqdExctnDt>',
        '      <Dbtr>',
        f'        <Nm>{_xml_escape(debtor_name)}</Nm>',
        '      </Dbtr>',
        '      <DbtrAcct>',
        '        <Id>',
        f'          <IBAN>{clean_debtor_iban}</IBAN>',
        '        </Id>',
        '      </DbtrAcct>',
        '      <DbtrAgt>',
        '        <FinInstnId>'
    ]

    if debtor_bic:
        xml_lines.append(f'          <BIC>{debtor_bic.strip().upper()}</BIC>')
    else:
        xml_lines.extend([
            '          <Othr>',
            '            <Id>NOTPROVIDED</Id>',
            '          </Othr>'
        ])

    xml_lines.extend([
        '        </FinInstnId>',
        '      </DbtrAgt>',
        '      <ChrgBr>SLEV</ChrgBr>'
    ])

    # Sezione CdtTrfTxInf per ogni transazione
    for tx in validated_transactions:
        xml_lines.extend([
            '      <CdtTrfTxInf>',
            '        <PmtId>',
            f'          <EndToEndId>{_xml_escape(tx["end_to_end_id"])}</EndToEndId>',
            '        </PmtId>',
            '        <Amt>',
            f'          <InstdAmt Ccy="{tx["currency"]}">{tx["amount"]:.2f}</InstdAmt>',
            '        </Amt>'
        ])

        if tx["creditor_bic"]:
            xml_lines.extend([
                '        <CdtrAgt>',
                '          <FinInstnId>',
                f'            <BIC>{tx["creditor_bic"].strip().upper()}</BIC>',
                '          </FinInstnId>',
                '        </CdtrAgt>'
            ])

        xml_lines.extend([
            '        <Cdtr>',
            f'          <Nm>{_xml_escape(tx["creditor_name"])}</Nm>',
            '        </Cdtr>',
            '        <CdtrAcct>',
            '          <Id>',
            f'            <IBAN>{tx["creditor_iban"]}</IBAN>',
            '          </Id>',
            '        </CdtrAcct>',
            '        <RmtInf>',
            f'          <Ustrd>{_xml_escape(tx["remittance_info"])}</Ustrd>',
            '        </RmtInf>',
            '      </CdtTrfTxInf>'
        ])

    xml_lines.extend([
        '    </PmtInf>',
        '  </CstmrCdtTrfInitn>',
        '</Document>'
    ])

    xml_content = "\n".join(xml_lines)

    # Scrittura su file se richiesto
    if out_xml_path:
        out_abs = os.path.abspath(out_xml_path)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        # Se esiste già, crea backup di sicurezza .bak
        if os.path.exists(out_abs):
            try:
                import shutil
                shutil.copy2(out_abs, out_abs + ".bak")
            except Exception:
                pass
        with open(out_abs, "w", encoding="utf-8") as f:
            f.write(xml_content)

    return xml_content


def _xml_escape(text: str) -> str:
    """Escape sicuro di caratteri speciali XML."""
    if text is None:
        return ""
    text_str = str(text)
    return (text_str.replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;")
                    .replace('"', "&quot;")
                    .replace("'", "&apos;"))


# ==============================================================================
# 5. ISPETTORE E PARSER SEPA PAIN.001 (PER VIEWER E AUDIT BANCARIO)
# ==============================================================================

def inspect_sepa_pain001(xml_source: str) -> Dict[str, Any]:
    """
    Esegue il parsing di un file XML pain.001 (o stringa XML) e restituisce
    un dizionario JSON strutturato con testata, ordinante, elenco transazioni,
    controllo di quadratura tra CtrlSum dichiarata e calcolata e validazione di ogni IBAN.
    """
    if not xml_source or not isinstance(xml_source, str):
        return {"success": False, "error": "Sorgente XML non valida o vuota"}

    # Determina se xml_source è un percorso file esistente o il contenuto grezzo
    if os.path.exists(xml_source) and os.path.isfile(xml_source):
        with open(xml_source, "r", encoding="utf-8", errors="replace") as f:
            xml_text = f.read()
        filename = os.path.basename(xml_source)
    else:
        xml_text = xml_source
        filename = "sepa_memory.xml"

    xml_sanitized = False
    try:
        root = ET.fromstring(xml_text)
    except Exception as e:
        sanitized_text = re.sub(r'&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)', '&amp;', xml_text)
        try:
            root = ET.fromstring(sanitized_text)
            xml_sanitized = True
        except Exception:
            return {"success": False, "filename": filename, "error": f"Errore parsing XML: {e}"}

    def _local_tag(elem) -> str:
        return elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag

    def _find_child(parent, name: str):
        if parent is None:
            return None
        for child in parent:
            if _local_tag(child) == name:
                return child
        return None

    def _find_text(parent, name: str, default: str = "") -> str:
        c = _find_child(parent, name)
        return (c.text or "").strip() if c is not None and c.text else default

    # Individuazione CstmrCdtTrfInitn
    initn = root if _local_tag(root) == "CstmrCdtTrfInitn" else _find_child(root, "CstmrCdtTrfInitn")
    if initn is None:
        return {"success": False, "filename": filename, "error": "Nodo CstmrCdtTrfInitn non trovato nell'XML"}

    # GrpHdr
    grp_hdr = _find_child(initn, "GrpHdr")
    msg_id = _find_text(grp_hdr, "MsgId")
    cre_dt_tm = _find_text(grp_hdr, "CreDtTm")
    hdr_nb_of_txs = _find_text(grp_hdr, "NbOfTxs")
    hdr_ctrl_sum = _find_text(grp_hdr, "CtrlSum")
    initg_pty_node = _find_child(grp_hdr, "InitgPty")
    initg_party = _find_text(initg_pty_node, "Nm")

    # PmtInf (può essercene più di uno, consideriamo il principale o tutti)
    pmt_infs = [c for c in initn if _local_tag(c) == "PmtInf"]
    
    transactions_list: List[Dict[str, Any]] = []
    total_calculated_sum = Decimal("0.00")
    all_ibans_valid = True

    debtor_info = {}

    for pmt_inf in pmt_infs:
        pmt_inf_id = _find_text(pmt_inf, "PmtInfId")
        pmt_mtd = _find_text(pmt_inf, "PmtMtd")
        reqd_exctn_dt = _find_text(pmt_inf, "ReqdExctnDt")
        pmt_tp_inf = _find_child(pmt_inf, "PmtTpInf")
        svc_lvl_node = _find_child(pmt_tp_inf, "SvcLvl") if pmt_tp_inf is not None else None
        svc_lvl = _find_text(svc_lvl_node, "Cd")
        chrg_br = _find_text(pmt_inf, "ChrgBr")
        ultmt_dbtr_node = _find_child(pmt_inf, "UltmtDbtr")
        ultmt_dbtr = _find_text(ultmt_dbtr_node, "Nm")

        dbtr_node = _find_child(pmt_inf, "Dbtr")
        debtor_name = _find_text(dbtr_node, "Nm")
        
        dbtr_acct = _find_child(pmt_inf, "DbtrAcct")
        dbtr_id = _find_child(dbtr_acct, "Id") if dbtr_acct is not None else None
        debtor_iban = _find_text(dbtr_id, "IBAN")

        dbtr_agt = _find_child(pmt_inf, "DbtrAgt")
        fin_instn = _find_child(dbtr_agt, "FinInstnId") if dbtr_agt is not None else None
        debtor_bic = _find_text(fin_instn, "BIC")

        debtor_iban_valid = validate_iban(debtor_iban) if debtor_iban else {"valid": False}
        if not debtor_iban_valid["valid"]:
            all_ibans_valid = False

        debtor_info = {
            "pmt_inf_id": pmt_inf_id,
            "pmt_mtd": pmt_mtd or "TRF",
            "svc_lvl": svc_lvl or None,
            "chrg_br": chrg_br or None,
            "ultmt_dbtr": ultmt_dbtr or None,
            "reqd_execution_date": reqd_exctn_dt,
            "debtor_name": debtor_name,
            "debtor_iban": debtor_iban,
            "debtor_bic": debtor_bic,
            "debtor_iban_valid": debtor_iban_valid["valid"],
            "debtor_iban_error": debtor_iban_valid.get("error")
        }

        # Transazioni CdtTrfTxInf
        for tx_node in [c for c in pmt_inf if _local_tag(c) == "CdtTrfTxInf"]:
            pmt_id = _find_child(tx_node, "PmtId")
            end_to_end_id = _find_text(pmt_id, "EndToEndId")

            amt_node = _find_child(tx_node, "Amt")
            instd_amt_node = _find_child(amt_node, "InstdAmt") if amt_node is not None else None
            amount_str = (instd_amt_node.text or "0").strip() if instd_amt_node is not None and instd_amt_node.text else "0"
            currency = instd_amt_node.attrib.get("Ccy", "EUR") if instd_amt_node is not None else "EUR"

            try:
                amt_dec = Decimal(amount_str).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            except Exception:
                amt_dec = Decimal("0.00")

            total_calculated_sum += amt_dec

            cdtr_node = _find_child(tx_node, "Cdtr")
            creditor_name = _find_text(cdtr_node, "Nm")
            pstl_adr = _find_child(cdtr_node, "PstlAdr")
            creditor_address = ""
            if pstl_adr is not None:
                strt = _find_text(pstl_adr, "StrtNm")
                bldg = _find_text(pstl_adr, "BldgNb")
                pst_cd = _find_text(pstl_adr, "PstCd")
                twn_nm = _find_text(pstl_adr, "TwnNm")
                ctry = _find_text(pstl_adr, "Ctry")
                street_full = f"{strt} {bldg}".strip() if (strt or bldg) else ""
                city_full = f"{pst_cd} {twn_nm}".strip() if (pst_cd or twn_nm) else ""
                parts = [p for p in [street_full, city_full] if p]
                if not parts:
                    adr_lines = [(c.text or "").strip() for c in pstl_adr if _local_tag(c) == "AdrLine" and c.text]
                    parts = [p for p in adr_lines if p]
                creditor_address = ", ".join(parts)
                if ctry:
                    creditor_address = f"{creditor_address} ({ctry})" if creditor_address else ctry

            cdtr_acct = _find_child(tx_node, "CdtrAcct")
            cdtr_id = _find_child(cdtr_acct, "Id") if cdtr_acct is not None else None
            creditor_iban = _find_text(cdtr_id, "IBAN")

            cdtr_agt = _find_child(tx_node, "CdtrAgt")
            cdtr_fin = _find_child(cdtr_agt, "FinInstnId") if cdtr_agt is not None else None
            creditor_bic = _find_text(cdtr_fin, "BIC")

            rmt_inf = _find_child(tx_node, "RmtInf")
            remittance = _find_text(rmt_inf, "Ustrd")

            cred_iban_valid = validate_iban(creditor_iban) if creditor_iban else {"valid": False}
            if not cred_iban_valid["valid"]:
                all_ibans_valid = False

            transactions_list.append({
                "end_to_end_id": end_to_end_id,
                "amount": float(amt_dec),
                "currency": currency,
                "creditor_name": creditor_name,
                "creditor_address": creditor_address or None,
                "creditor_iban": creditor_iban,
                "creditor_bic": creditor_bic,
                "remittance_info": remittance,
                "iban_valid": cred_iban_valid["valid"],
                "iban_error": cred_iban_valid.get("error")
            })

    # Verifica quadratura
    declared_ctrl_sum_dec = Decimal(hdr_ctrl_sum) if hdr_ctrl_sum else Decimal("0.00")
    declared_nb_of_txs_int = int(hdr_nb_of_txs) if hdr_nb_of_txs and hdr_nb_of_txs.isdigit() else 0
    calculated_nb_of_txs = len(transactions_list)

    ctrl_sum_matches = (abs(declared_ctrl_sum_dec - total_calculated_sum) < Decimal("0.001"))
    nb_of_txs_matches = (declared_nb_of_txs_int == calculated_nb_of_txs)

    quadratura_ok = ctrl_sum_matches and nb_of_txs_matches and all_ibans_valid

    return {
        "success": True,
        "filename": filename,
        "xml_sanitized": xml_sanitized,
        "header": {
            "msg_id": msg_id,
            "creation_datetime": cre_dt_tm,
            "declared_nb_of_txs": declared_nb_of_txs_int,
            "declared_ctrl_sum": float(declared_ctrl_sum_dec),
            "initiating_party": initg_party
        },
        "debtor": debtor_info,
        "transactions_count": calculated_nb_of_txs,
        "transactions": transactions_list,
        "quadratura": {
            "all_checks_passed": quadratura_ok,
            "declared_ctrl_sum": float(declared_ctrl_sum_dec),
            "calculated_ctrl_sum": float(total_calculated_sum),
            "ctrl_sum_matches": ctrl_sum_matches,
            "declared_nb_of_txs": declared_nb_of_txs_int,
            "calculated_nb_of_txs": calculated_nb_of_txs,
            "nb_of_txs_matches": nb_of_txs_matches,
            "all_ibans_valid": all_ibans_valid
        }
    }


# ==============================================================================
# 6. CLI AUTONOMA
# ==============================================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="tools/sepa_validators.py - Validatore Fiscale e Generatore SEPA pain.001"
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando operativo")

    # validate-iban
    p_iban = subparsers.add_parser("validate-iban", help="Valida un codice IBAN (con controllo CIN ABI per IT)")
    p_iban.add_argument("iban", help="Codice IBAN da verificare")

    # validate-piva
    p_piva = subparsers.add_parser("validate-piva", help="Valida una Partita IVA italiana")
    p_piva.add_argument("piva", help="Partita IVA da verificare (con o senza prefisso IT)")

    # validate-cf
    p_cf = subparsers.add_parser("validate-cf", help="Valida un Codice Fiscale (16 caratteri o 11 numerico)")
    p_cf.add_argument("cf", help="Codice Fiscale da verificare")

    # generate-sepa
    p_gen = subparsers.add_parser("generate-sepa", help="Genera XML SEPA pain.001.001.03 da JSON")
    p_gen.add_argument("--payload", required=True, help="Percorso file JSON o stringa JSON con i dati bonifici")
    p_gen.add_argument("--out", help="Percorso file XML di output da salvare")
    p_gen.add_argument("--allow-warnings", action="store_true", help="Non bloccare su IBAN non validi (debug)")

    # inspect-sepa
    p_insp = subparsers.add_parser("inspect-sepa", help="Ispeziona file XML SEPA pain.001")
    p_insp.add_argument("xml_file", help="Percorso file XML pain.001 da ispezionare")
    p_insp.add_argument("--pretty", action="store_true", help="Formatta output JSON con indentazione")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command == "validate-iban":
        res = validate_iban(args.iban)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0 if res["valid"] else 1)

    elif args.command == "validate-piva":
        res = validate_partita_iva(args.piva)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0 if res["valid"] else 1)

    elif args.command == "validate-cf":
        res = validate_codice_fiscale(args.cf)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0 if res["valid"] else 1)

    elif args.command == "generate-sepa":
        payload_data = None
        if os.path.exists(args.payload):
            with open(args.payload, "r", encoding="utf-8") as f:
                payload_data = json.load(f)
        else:
            payload_data = json.loads(args.payload)

        try:
            xml_str = generate_sepa_pain001(payload_data, out_xml_path=args.out, allow_warnings=args.allow_warnings)
            if args.out:
                print(f"File SEPA generato con successo in: {args.out}")
            else:
                print(xml_str)
            sys.exit(0)
        except Exception as e:
            print(f"ERRORE GENERAZIONE SEPA: {e}", file=sys.stderr)
            sys.exit(1)

    elif args.command == "inspect-sepa":
        res = inspect_sepa_pain001(args.xml_file)
        indent = 2 if args.pretty else None
        print(json.dumps(res, indent=indent, ensure_ascii=False))
        sys.exit(0 if res.get("success") else 1)


if __name__ == "__main__":
    main()
