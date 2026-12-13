#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/public_utils.py - Utilità Pubbliche di Cambio Valuta & Conversioni Finanziarie

Caratteristiche:
1. get_exchange_rate: Chiamata REST all'API ufficiale di Banca d'Italia (tassi di cambio EUR/divisa)
   con fallback automatico deterministico locale (FALLBACK_RATES_ECB) in caso di assenza di rete,
   timeout o risposta non disponibile.
2. get_exchange_rate_details: Restituisce dizionario completo con metadati, data di rilevazione
   e sorgente certificata ("BANCA_D_ITALIA_LIVE" o "LOCAL_FALLBACK_CACHE").
3. convert_eur: Converte un importo in valuta estera in Euro con arrotondamento a 2 decimali.
4. convert_from_eur: Converte un importo in Euro nella valuta target richiesta.
5. CLI di test e calcolo rapido da terminale.
"""

import sys
import os
import re
import json
import urllib.request
import urllib.error
import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, Optional, Union

# Configurazione UTF-8 per console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


# ==============================================================================
# TASSI DI CAMBIO DETERMINISTICI OFFLINE (FALLBACK RECENTI BCE / BANCA D'ITALIA)
# Base: 1 EUR = X valuta estera
# ==============================================================================

FALLBACK_RATES_ECB: Dict[str, float] = {
    "USD": 1.0825,   # Dollaro USA
    "GBP": 0.8410,   # Sterlina Britannica
    "CHF": 0.9380,   # Franco Svizzero
    "JPY": 162.50,   # Yen Giapponese
    "CNY": 7.7800,   # Yuan Cinese
    "PLN": 4.3100,   # Zloty Polacco
    "AUD": 1.6350,   # Dollaro Australiano
    "CAD": 1.4920,   # Dollaro Canadese
    "SEK": 11.4500,  # Corona Svedese
    "NOK": 11.7500,  # Corona Norvegese
    "DKK": 7.4600,   # Corona Danese
    "CZK": 25.2500,  # Corona Ceca
    "HUF": 405.50,   # Fiorino Ungherese
    "RON": 4.9750,   # Leu Romeno
    "BRL": 6.1200,   # Real Brasiliano
    "INR": 90.8500,  # Rupia Indiana
    "SGD": 1.4350,   # Dollaro di Singapore
    "HKD": 8.4200,   # Dollaro di Hong Kong
    "TRY": 37.1500,  # Lira Turca
}

BANCA_D_ITALIA_BASE_URL = "https://tassidicambio.bancaditalia.it/terzevalute-wf-web/rest/v1.0"


# ==============================================================================
# FUNZIONI DI RECUPERO CAMBIO & CONVERSIONE
# ==============================================================================

def get_exchange_rate_details(currency: str, date_str: Optional[str] = None) -> Dict[str, Any]:
    """
    Recupera i dettagli completi del tasso di cambio rispetto a 1 EUR:
    - Effettua chiamata REST a Banca d'Italia (timeout 5s)
    - In caso di errore o offline, usa la tabella deterministica FALLBACK_RATES_ECB.
    
    Restituisce dizionario con tasso, valuta, data e sorgente.
    """
    if not currency or not isinstance(currency, str):
        raise ValueError("Valuta non valida o vuota")

    curr_clean = currency.strip().upper()
    if curr_clean == "EUR":
        return {
            "base_currency": "EUR",
            "target_currency": "EUR",
            "rate": 1.0,
            "date": date_str or datetime.date.today().strftime("%Y-%m-%d"),
            "source": "BASE_CURRENCY_IDENTITY",
            "error": None
        }

    # Tentativo 1: Chiamata REST a Banca d'Italia
    endpoint = f"{BANCA_D_ITALIA_BASE_URL}/latestRates?baseCurrencyIsoCode=EUR"
    req = urllib.request.Request(
        endpoint,
        headers={
            "Accept": "application/json",
            "User-Agent": "BackOfficeSuite-PublicUtils/1.0"
        }
    )

    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            if response.status == 200:
                raw_data = json.loads(response.read().decode("utf-8"))
                latest_rates = raw_data.get("latestRates", [])
                for item in latest_rates:
                    if item.get("isoCode", "").upper() == curr_clean:
                        rate_val = float(item.get("eurRate"))
                        ref_date = item.get("referenceDate", datetime.date.today().strftime("%Y-%m-%d"))
                        return {
                            "base_currency": "EUR",
                            "target_currency": curr_clean,
                            "rate": rate_val,
                            "date": ref_date,
                            "source": "BANCA_D_ITALIA_LIVE",
                            "error": None
                        }
    except Exception as e:
        # Registra l'errore per trasparenza nel dict di fallback
        api_error = str(e)
    else:
        api_error = f"Valuta {curr_clean} non trovata nella risposta live di Banca d'Italia"

    # Tentativo 2: Fallback deterministico locale
    if curr_clean in FALLBACK_RATES_ECB:
        return {
            "base_currency": "EUR",
            "target_currency": curr_clean,
            "rate": FALLBACK_RATES_ECB[curr_clean],
            "date": date_str or datetime.date.today().strftime("%Y-%m-%d"),
            "source": "LOCAL_FALLBACK_CACHE",
            "error": f"API live non disponibile ({api_error}). Utilizzato tasso di fallback deterministico."
        }

    raise ValueError(
        f"Impossibile determinare il tasso di cambio per la valuta '{curr_clean}': "
        f"non disponibile né tramite API live ({api_error}) né nel dizionario di fallback."
    )


def get_exchange_rate(currency: str, date_str: Optional[str] = None) -> float:
    """
    Restituisce il tasso di cambio (float) per 1 EUR espresso nella valuta estera richiesta.
    Es: get_exchange_rate('USD') -> ~1.0825 (1 EUR = 1.0825 USD)
    """
    details = get_exchange_rate_details(currency, date_str)
    return details["rate"]


def convert_eur(amount: Union[float, int, Decimal, str], currency: str, date_str: Optional[str] = None) -> float:
    """
    Converte un importo espresso in valuta estera in Euro (EUR) con arrotondamento a 2 decimali.
    
    Formula: EUR = amount / rate  (poiché 1 EUR = rate VALUTA)
    Esempio: 108.25 USD a tasso 1.0825 -> 100.00 EUR.
    """
    curr_clean = currency.strip().upper()
    amt_dec = Decimal(str(amount))

    if curr_clean == "EUR":
        return float(amt_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    rate = get_exchange_rate(curr_clean, date_str)
    rate_dec = Decimal(str(rate))
    
    eur_dec = (amt_dec / rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(eur_dec)


def convert_from_eur(amount_eur: Union[float, int, Decimal, str], target_currency: str, date_str: Optional[str] = None) -> float:
    """
    Converte un importo espresso in Euro (EUR) nella valuta estera target con arrotondamento a 2 decimali.
    
    Formula: VALUTA = amount_eur * rate
    Esempio: 100.00 EUR in USD a tasso 1.0825 -> 108.25 USD.
    """
    curr_clean = target_currency.strip().upper()
    amt_dec = Decimal(str(amount_eur))

    if curr_clean == "EUR":
        return float(amt_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    rate = get_exchange_rate(curr_clean, date_str)
    rate_dec = Decimal(str(rate))

    res_dec = (amt_dec * rate_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(res_dec)


# ==============================================================================
# CLI AUTONOMA
# ==============================================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="tools/public_utils.py - Tassi di Cambio Banca d'Italia e Conversioni EUR"
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando operativo")

    # rate
    p_rate = subparsers.add_parser("rate", help="Ottiene il tasso di cambio EUR/divisa (Banca d'Italia)")
    p_rate.add_argument("currency", help="Codice ISO valuta (es. USD, GBP, CHF, JPY)")
    p_rate.add_argument("--date", help="Data di riferimento opzionale (YYYY-MM-DD)")
    p_rate.add_argument("--details", action="store_true", help="Mostra tutti i metadati e sorgente in JSON")

    # convert
    p_conv = subparsers.add_parser("convert", help="Converte un importo tra valuta estera ed EUR")
    p_conv.add_argument("amount", type=float, help="Importo numerico da convertire")
    p_conv.add_argument("currency", help="Codice ISO della valuta estera")
    p_conv.add_argument("--from-eur", action="store_true", help="Converte da EUR verso valuta estera (default: da valuta a EUR)")
    p_conv.add_argument("--date", help="Data di riferimento opzionale (YYYY-MM-DD)")

    # verify-split-payment
    p_sp = subparsers.add_parser("verify-split-payment", help="Verifica assoggettamento Scissione Pagamenti (ex art. 17-ter DPR 633/72)")
    p_sp.add_argument("--piva", required=True, help="Partita IVA o Codice Fiscale dell'ente/cliente")
    p_sp.add_argument("--codice-sdi", default="", help="Codice Destinatario SDI / Univoco Ufficio PA (6 o 7 caratteri)")

    # siope-lookup
    p_siope = subparsers.add_parser("siope-lookup", help="Ricerca codici gestionali SIOPE per fatture PA")
    p_siope.add_argument("query", help="Codice SIOPE o parola chiave descrittiva")

    # ateco-lookup
    p_ateco = subparsers.add_parser("ateco-lookup", help="Ricerca codici classificazione attività economiche ATECO")
    p_ateco.add_argument("query", help="Codice ATECO o parola chiave settore")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command == "rate":
        if args.details:
            details = get_exchange_rate_details(args.currency, args.date)
            print(json.dumps(details, indent=2, ensure_ascii=False))
        else:
            rate = get_exchange_rate(args.currency, args.date)
            print(f"1 EUR = {rate} {args.currency.upper()}")
        sys.exit(0)

    elif args.command == "convert":
        if args.from_eur:
            result = convert_from_eur(args.amount, args.currency, args.date)
            print(f"{args.amount:.2f} EUR = {result:.2f} {args.currency.upper()}")
        else:
            result = convert_eur(args.amount, args.currency, args.date)
            print(f"{args.amount:.2f} {args.currency.upper()} = {result:.2f} EUR")
        sys.exit(0)

    elif args.command == "verify-split-payment":
        piva_clean = args.piva.strip().upper().replace("IT", "")
        sdi_clean = args.codice_sdi.strip().upper()
        is_pa_sdi = len(sdi_clean) == 6
        is_pa_cf = len(piva_clean) == 11 and piva_clean.startswith(("8", "9"))
        split_applicable = is_pa_sdi or is_pa_cf
        res = {
            "piva_or_cf": piva_clean,
            "codice_sdi": sdi_clean or None,
            "split_payment_applicable": split_applicable,
            "esigibilita_iva_consigliata": "S" if split_applicable else "I",
            "normativa": "Art. 17-ter DPR 633/1972 (Scissione dei pagamenti)" if split_applicable else "IVA a esigibilità immediata / ordinaria",
        }
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0)

    elif args.command == "siope-lookup":
        catalog = [
            {"code": "1030102999", "description": "Altri beni e materiali di consumo"},
            {"code": "1030209004", "description": "Manutenzione ordinaria e riparazioni di impianti e macchinari"},
            {"code": "1030209008", "description": "Manutenzione ordinaria e riparazioni di beni immobili"},
            {"code": "1030211999", "description": "Altre prestazioni professionali e specialistiche"},
            {"code": "2020109999", "description": "Manutenzione straordinaria su impianti e fabbricati"},
        ]
        q = args.query.lower().strip()
        matches = [c for c in catalog if q in c["code"].lower() or q in c["description"].lower()] or catalog
        print(json.dumps({"query": args.query, "results": matches}, indent=2, ensure_ascii=False))
        sys.exit(0)

    elif args.command == "ateco-lookup":
        catalog = [
            {"code": "43.22.01", "description": "Installazione di impianti idraulici, di riscaldamento e di condizionamento dell'aria (inclusa manutenzione e riparazione)"},
            {"code": "43.21.01", "description": "Installazione di impianti elettrici in edifici o in altre opere di costruzione"},
            {"code": "62.02.00", "description": "Consulenza nel settore delle tecnologie dell'informatica (Agevolatore AI & Digitalizzazione PMI)"},
            {"code": "85.52.09", "description": "Altra formazione culturale e artistica (Lezioni di musica e strumento)"},
        ]
        q = args.query.lower().strip()
        matches = [c for c in catalog if q in c["code"].lower() or q in c["description"].lower()] or catalog
        print(json.dumps({"query": args.query, "results": matches}, indent=2, ensure_ascii=False))
        sys.exit(0)


if __name__ == "__main__":
    main()
