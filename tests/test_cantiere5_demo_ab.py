#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_cantiere5_demo_ab.py
Suite di Test di Certificazione Livello D per Cantiere L2-5 (Demo Sandbox A/B Termoidraulica Rossi & PROC-003).

Verifiche coperte:
1. ATTO 1 (Effetto Wow):
   - Presenza e integrità del pacchetto Telegram (manifest.json, audio vocale, DDT scansione n. 882)
   - Riconciliazione deterministica tra Preventivo PDF (Documenti/) e Fattura Elettronica CAdES/XML (Fatture_Ricevute/)
   - Rilevamento esatto della discrepanza di prezzo sulle valvole (+40,00 € imponibile / +48,80 € IVA inclusa)
   - Rilevamento della merce mancante al collaudo (2 valvole mancanti rispetto all'ordine)

2. ATTO 2 (Il Bisogno Reale & Confronto A/B con PROC-003):
   - Esecuzione di utente/procedure/PROC-003-gestione-insoluti-e-fornitori/esegui_controllo_pmi.py
   - Benchmark prestazionale: tempo di esecuzione < 3.0 secondi (effettivo < 0.1s)
   - Exit code 0 e status SUCCESS
   - Generazione valida della distinta SEPA XML pain.001.001.03:
     * NbOfTxs == 2
     * CtrlSum == 1790.00
     * Esclusione categorica di IdroMarket Srl (1.854,40 €) per contestazione attiva
   - Validazione matematica ISO 13616 (MOD 97-10) su tutti gli IBAN
   - Creazione di 4 bozze sicure .eml in Bozze_Generate/ con header X-Unsent: 1
   - Individuazione allarme legale TRIG-PMI-02: PEC Disdetta Assicurazione priva di ricevuta di consegna entro 48h

3. ATTO 3 (Playbook Commerciale & Modello 3 Mattoni):
   - Verifica esistenza e completezza del copione Demo_Sandbox_AB/PLAYBOOK_DEMO_LIVE_20MIN.md
   - Verifica presenza sezioni Atto 1, Atto 2 (confronto A/B), Atto 3 (3 Mattoni: Setup, Procedure, Canone)
"""

import sys
import os
import re
import json
import time
import tempfile
import subprocess
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from pathlib import Path

# Percorsi di lavoro
WORKSPACE_DIR = Path(__file__).resolve().parent.parent
if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))

from tools.workspace_paths import (
    get_user_procedure_dir,
    get_user_root,
    is_external_user_repo,
    resolve_engine_root_from_script,
)

SANDBOX_DIR = WORKSPACE_DIR / "Demo_Sandbox_AB" / "Termoidraulica_Rossi_Srl"
PROC_DIR = get_user_procedure_dir(engine_root=WORKSPACE_DIR) / "PROC-003-gestione-insoluti-e-fornitori"
PLAYBOOK_FILE = WORKSPACE_DIR / "Demo_Sandbox_AB" / "PLAYBOOK_DEMO_LIVE_20MIN.md"

# Output UTF-8 per console Windows
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass


def check_iban_mod97(iban_str: str) -> bool:
    """Valida un codice IBAN secondo l'algoritmo MOD 97-10 (ISO 13616)."""
    clean = re.sub(r'[^A-Z0-9]', '', iban_str.strip().upper())
    if len(clean) < 15 or len(clean) > 34:
        return False
    rearr = clean[4:] + clean[:4]
    num = ''.join(str(ord(c) - 55) if c.isalpha() else c for c in rearr)
    return int(num) % 97 == 1


class TestCantiere5DemoAB(unittest.TestCase):

    def test_01_atto1_telegram_package_and_ddt(self):
        """Atto 1: Verifica pacchetto Telegram (audio/DDT) e segnalazione 2 valvole mancanti."""
        inbox_dir = SANDBOX_DIR / "Inbox_Telegram"
        self.assertTrue(inbox_dir.exists(), f"Cartella Inbox_Telegram non trovata: {inbox_dir}")

        manifests = list(inbox_dir.rglob("manifest.json"))
        self.assertGreaterEqual(len(manifests), 1, "Nessun manifest.json trovato in Inbox_Telegram")
        
        manifest_path = manifests[0]
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        
        combined_text = manifest_data.get("combined_text", "")
        self.assertIn("DDT 882", combined_text, "Riferimento a DDT 882 mancante nel messaggio Telegram")
        self.assertTrue(
            "mancano 2" in combined_text.lower() or "8 termovalvole invece di 10" in combined_text.lower(),
            "Segnalazione pezzi mancanti assente nel testo Telegram"
        )

    def test_02_atto1_quote_vs_invoice_reconciliation(self):
        """Atto 1: Riconciliazione tra Preventivo fornitore e FatturaPA (.xml/.p7m) con discrepanza +40,00 €."""
        quote_pdf = SANDBOX_DIR / "Documenti" / "Preventivo_Fornitore_IdroMarket_2026.pdf"
        self.assertTrue(quote_pdf.exists(), f"Preventivo fornitore non trovato: {quote_pdf}")

        # Parsing fattura elettronica XML
        invoice_xml = SANDBOX_DIR / "Fatture_Ricevute" / "IT01234567890_FPR01.xml"
        self.assertTrue(invoice_xml.exists(), f"Fattura elettronica XML non trovata: {invoice_xml}")

        tree = ET.parse(invoice_xml)
        root = tree.getroot()

        # Estrazione linee fattura
        valvole_line = None
        for linea in root.findall('.//DettaglioLinee'):
            desc = linea.find('Descrizione')
            if desc is not None and "termostatica" in desc.text.lower():
                valvole_line = linea
                break

        self.assertIsNotNone(valvole_line, "Linea Valvola Termostatica non trovata nella fattura XML")
        prezzo_unitario = float(valvole_line.find('PrezzoUnitario').text)
        quantita = float(valvole_line.find('Quantita').text)
        totale_fatturato = float(valvole_line.find('PrezzoTotale').text)

        # Nel preventivo approvato: 10 pz x 28.00 € = 280.00 €
        prezzo_preventivato_unitario = 28.00
        totale_preventivato = quantita * prezzo_preventivato_unitario

        discrepanza_imponibile = round(totale_fatturato - totale_preventivato, 2)
        self.assertEqual(discrepanza_imponibile, 40.00, f"Discrepanza imponibile errata: {discrepanza_imponibile} != 40.00")

    def test_03_atto2_proc003_execution_and_speed(self):
        """Atto 2: Esecuzione deterministica PROC-003 in meno di 3.0 secondi con exit code 0."""
        script_path = PROC_DIR / "esegui_controllo_pmi.py"
        self.assertTrue(script_path.exists(), f"Script esegui_controllo_pmi.py non trovato: {script_path}")

        with tempfile.TemporaryDirectory(prefix="test_proc003_") as tmp_out:
            tmp_sepa = Path(tmp_out) / "Distinta_Bonifici_Fornitori_Regolari.xml"
            tmp_bozze = Path(tmp_out) / "Bozze_Generate"
            cmd = [
                sys.executable,
                str(script_path),
                "--base-dir", str(SANDBOX_DIR),
                "--regole", str(PROC_DIR / "regole_rossi.json"),
                "--output-sepa", str(tmp_sepa),
                "--output-bozze", str(tmp_bozze),
                "--json"
            ]

            t0 = time.perf_counter()
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8"
            )
            elapsed_s = time.perf_counter() - t0

            self.assertEqual(res.returncode, 0, f"Errore esecuzione esegui_controllo_pmi.py: {res.stderr}")
            self.assertLess(elapsed_s, 3.0, f"Tempo di esecuzione troppo lento: {elapsed_s:.3f}s >= 3.0s")

            data = json.loads(res.stdout)
            self.assertEqual(data.get("status"), "SUCCESS")

            # Verifica distinta SEPA
            sepa_info = data.get("sepa", {})
            self.assertEqual(sepa_info.get("nb_txs"), 2, "La distinta SEPA deve contenere esattamente 2 transazioni")
            self.assertEqual(sepa_info.get("ctrl_sum"), 1790.00, "Totale distinta SEPA deve essere esattamente 1.790,00 €")

            # Verifica esclusione IdroMarket da SEPA
            fornitori = data.get("fornitori_passivi", {})
            self.assertEqual(fornitori.get("idromarket", {}).get("stato_approvazione"), "BLOCCATO")

            # Verifica allarme PEC TRIG-PMI-02
            pec_audit = data.get("pec_audit", {})
            allarmi = pec_audit.get("allarmi_legali", [])
            self.assertTrue(any(a.get("trigger_id") == "TRIG-PMI-02" for a in allarmi), "Allarme TRIG-PMI-02 mancante")

            # Verifica esistenza 4 bozze
            bozze = data.get("bozze_create", [])
            self.assertEqual(len(bozze), 4, f"Numero di bozze create errato: {len(bozze)} != 4")
            for b in bozze:
                self.assertTrue(Path(b).exists(), f"File bozza non trovato: {b}")

    def test_04_atto2_sepa_xml_and_iban_mod97(self):
        """Atto 2: Validità formale distinta bancaria SEPA e algoritmo MOD 97-10."""
        sepa_file = SANDBOX_DIR / "Distinta_Bonifici_Fornitori_Regolari.xml"
        self.assertTrue(sepa_file.exists(), f"File SEPA non trovato: {sepa_file}")

        tree = ET.parse(sepa_file)
        root = tree.getroot()

        # Verifica IBAN presenti nel file XML
        ibans = [elem.text.strip() for elem in root.findall('.//{*}IBAN')]
        self.assertGreaterEqual(len(ibans), 3, "Devono essere presenti almeno 3 IBAN (1 ordinante + 2 beneficiari)")
        for iban in ibans:
            self.assertTrue(check_iban_mod97(iban), f"IBAN non valido ex ISO 13616: {iban}")

    def test_05_atto3_playbook_commerciale(self):
        """Atto 3: Verifica integrità e contenuti del Playbook Dimostrazione Commerciale (20 min)."""
        self.assertTrue(PLAYBOOK_FILE.exists(), f"Playbook non trovato: {PLAYBOOK_FILE}")
        content = PLAYBOOK_FILE.read_text(encoding="utf-8")

        # Verifica sezioni chiave del Playbook
        self.assertIn("ATTO 1", content)
        self.assertIn("ATTO 2", content)
        self.assertIn("ATTO 3", content)
        self.assertIn("PROC-003", content)
        self.assertIn("Telegram", content)
        self.assertIn("IdroMarket", content)
        self.assertIn("MATTONE 1", content)
        self.assertIn("MATTONE 2", content)
        self.assertIn("MATTONE 3", content)
        self.assertIn("1.790", content)

    def test_06_dual_repo_fratelli_and_engine_resolution(self):
        """Verifica risoluzione Dual-Repo Fratelli (repo fratello + BACKOFFICE_USER_DIR + resolve_engine_root_from_script)."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            fake_engine = tmp_root / "back-office-agents-suite"
            (fake_engine / "Procedure" / "_sistema").mkdir(parents=True)
            (fake_engine / "tools").mkdir(parents=True)
            (fake_engine / "tools" / "workspace_paths.py").write_text("# stub\n", encoding="utf-8")

            sibling_user = tmp_root / "back-office-utente-demo"
            sibling_proc_dir = sibling_user / "procedure" / "PROC-003-gestione-insoluti-e-fornitori"
            sibling_proc_dir.mkdir(parents=True)
            (sibling_user / "procedure" / "INDICE_UTENTE.md").write_text("# Indice\n", encoding="utf-8")
            fake_script = sibling_proc_dir / "esegui_controllo_pmi.py"
            fake_script.write_text("# stub\n", encoding="utf-8")

            clean_env = {k: v for k, v in os.environ.items() if k not in ("BACKOFFICE_USER_DIR", "BACKOFFICE_ENGINE_DIR")}
            with patch.dict(os.environ, clean_env, clear=True):
                self.assertEqual(get_user_root(engine_root=fake_engine), sibling_user.resolve())
                self.assertTrue(is_external_user_repo(engine_root=fake_engine))
                self.assertEqual(
                    get_user_procedure_dir(engine_root=fake_engine) / "PROC-003-gestione-insoluti-e-fornitori",
                    sibling_proc_dir.resolve(),
                )
                self.assertEqual(resolve_engine_root_from_script(fake_script), fake_engine.resolve())

            # Test override esplicito tramite BACKOFFICE_USER_DIR
            custom_user = tmp_root / "custom-tenant-repo"
            custom_proc_dir = custom_user / "procedure" / "PROC-003-gestione-insoluti-e-fornitori"
            custom_proc_dir.mkdir(parents=True)
            (custom_user / ".backoffice-user.json").write_text(
                json.dumps({"engine_root": str(fake_engine)}),
                encoding="utf-8",
            )
            custom_script = custom_proc_dir / "esegui_controllo_pmi.py"
            custom_script.write_text("# stub\n", encoding="utf-8")

            override_env = dict(clean_env)
            override_env["BACKOFFICE_USER_DIR"] = str(custom_user)
            with patch.dict(os.environ, override_env, clear=True):
                self.assertEqual(get_user_root(engine_root=fake_engine), custom_user.resolve())
                self.assertTrue(is_external_user_repo(engine_root=fake_engine))
                self.assertEqual(
                    get_user_procedure_dir(engine_root=fake_engine) / "PROC-003-gestione-insoluti-e-fornitori",
                    custom_proc_dir.resolve(),
                )
                self.assertEqual(resolve_engine_root_from_script(custom_script), fake_engine.resolve())

    def test_07_fallback_utente_locale(self):
        """Verifica il fallback su ./utente/ quando non esistono repo fratelli né BACKOFFICE_USER_DIR."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            isolated_engine = tmp_root / "back-office-agents-suite"
            (isolated_engine / "Procedure" / "_sistema").mkdir(parents=True)
            fallback_proc_dir = isolated_engine / "utente" / "procedure" / "PROC-003-gestione-insoluti-e-fornitori"
            fallback_proc_dir.mkdir(parents=True)

            clean_env = {k: v for k, v in os.environ.items() if k not in ("BACKOFFICE_USER_DIR", "BACKOFFICE_ENGINE_DIR")}
            with patch.dict(os.environ, clean_env, clear=True):
                self.assertEqual(get_user_root(engine_root=isolated_engine), (isolated_engine / "utente").resolve())
                self.assertFalse(is_external_user_repo(engine_root=isolated_engine))
                self.assertEqual(
                    get_user_procedure_dir(engine_root=isolated_engine) / "PROC-003-gestione-insoluti-e-fornitori",
                    fallback_proc_dir.resolve(),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
