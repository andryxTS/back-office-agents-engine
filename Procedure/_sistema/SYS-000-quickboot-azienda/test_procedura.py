#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_procedura.py - Suite di Test Automatizzati per SYS-000 (quickboot-azienda v2.0)
Collauda in modo deterministico:
1. Status, Show e Diagnostica (console e JSON);
2. Check-Domain e Protocollo Lazy-Discovery (domini configurati vs mancanti);
3. Validazione Matematica Fiscale e Bancaria (IBAN, P.IVA, CF validi vs invalidi);
4. Aggiornamento Atomico (set) canonico v2 + remap alias v1 senza creare duplicati;
5. Migrazione idempotente v1.0 -> v2.0 (`migrate-v2`, dry-run, backup `.bak`, clean-demo, estrazione fuori-perimetro);
6. Conformità a config_schema.json (Draft 7 v2.0);
7. Auto-inizializzazione su clone pulito e architettura Dual-Repo Fratelli / BACKOFFICE_USER_DIR.
"""

import sys
import os
import re
import json
import shutil
import tempfile
import subprocess
import unittest
from pathlib import Path

# Configurazione encoding console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = SCRIPT_DIR.parent.parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools.workspace_paths import (
    get_user_root,
    get_profilo_azienda_json,
    get_profilo_azienda_md,
    get_engine_profile_template,
)

PROJECT_ROOT = ENGINE_ROOT
MANAGER_SCRIPT = SCRIPT_DIR / "quickboot_manager.py"
TEMPLATE_PATH = get_engine_profile_template(ENGINE_ROOT)
USER_ROOT = get_user_root(ENGINE_ROOT)
PROFILE_PATH = get_profilo_azienda_json(user_root=USER_ROOT, engine_root=ENGINE_ROOT)
MD_PATH = get_profilo_azienda_md(user_root=USER_ROOT, engine_root=ENGINE_ROOT)
SCHEMA_PATH = SCRIPT_DIR / "config_schema.json"


def _realistic_v1_profile_fixture() -> dict:
    """Fixture realistica v1.0 con tutti gli alias storici, libretto postale, Demo_Sandbox_AB e dati extra."""
    return {
        "schema_version": "1.0",
        "last_updated": "2026-11-23T14:32:07",
        "onboarding_status": "PARTIAL",
        "anagrafica": {
            "ragione_sociale": "Studio Demo S.r.l.",
            "partita_iva": "02468135799",
            "codice_fiscale": "RSSMRA80A01H501U",
            "codice_destinatario_sdi": "N92GLON",
            "regime_fiscale": "RF01",
            "sede_legale": "Trieste (TS)",
            "rappresentante_legale": "Mario Rossi",
            "iban_principale": "IT60X0542811101000000123456",
            "bic_swift": "BPPIITRRXXX",
            "iban_principali": [
                {
                    "etichetta": "Conto BancoPosta Principale",
                    "iban": "IT60X0542811101000000123456",
                    "banca": "Poste Italiane Spa",
                    "bic": "BPPIITRRXXX",
                    "abi": "05428",
                    "cab": "11101",
                    "numero_conto": "000000123456",
                    "cin": "X",
                }
            ],
            "banca_appoggio": "Poste Italiane Spa",
            "numero_conto": "000000123456",
            "cin": "X",
            "abi": "05428",
            "cab": "11101",
            "libretto_postale": "43793991",
            "ateco_primario": "62.10.00 - Attività di programmazione informatica",
            "ateco_secondario": "85.52.01 - Corsi di danza",
            "codici_ateco": {
                "primario": {
                    "codice": "62.10.00",
                    "descrizione": "Attività di programmazione informatica",
                },
                "secondario": {
                    "codice": "85.52.01",
                    "descrizione": "Corsi di danza",
                },
            },
        },
        "canali_comunicazione": {
            "email_ordinaria": {
                "tipo": "gmail_and_imap",
                "indirizzo_primario": "mario.rossi@gmail.com",
                "indirizzo_secondario": "info@studiodemo.it",
                "stato": "CONFIGURATO",
            },
            "pec": {
                "indirizzo": "[NON CONFIGURATO]",
                "provider": "[NON CONFIGURATO]",
                "account_key": "[NON CONFIGURATO]",
                "cartella_locale_eml": "[NON CONFIGURATO]",
                "stato": "[NON CONFIGURATO]",
            },
            "calendario_primario": {
                "tipo": "google_calendar",
                "account": "mario.rossi@gmail.com",
                "stato": "CONFIGURATO",
            },
            "email_accounts": [
                {
                    "alias": "netsons_demo",
                    "email": "info@studiodemo.it",
                    "display_name": "Mario Rossi",
                    "tipo": "standard",
                    "provider": "netsons",
                    "imap_host": "mail.studiodemo.it",
                    "imap_port": 993,
                    "imap_ssl": True,
                    "smtp_host": "mail.studiodemo.it",
                    "smtp_port": 465,
                    "smtp_ssl": True,
                    "drafts_folder": "INBOX.Drafts",
                    "is_default": True,
                    "transport": "auto",
                    "stato": "CONFIGURATO",
                }
            ],
        },
        "fonti_dati_percorsi": {
            "rubrica": {
                "tipo": "vcard",
                "percorso_file_vcf_o_csv": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale/rubrica_contatti.vcf",
                "stato": "CONFIGURATO",
            },
            "rubrica_contatti": {
                "tipo": "vcard",
                "percorso_file_vcf_o_csv": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale/rubrica_contatti.vcf",
                "stato": "CONFIGURATO",
            },
            "nas_archivio": {
                "percorso": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale",
                "percorso_radice": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale",
                "indice_fts_attivo": True,
                "stato": "CONFIGURATO",
            },
            "scansioni_inbox": {
                "percorso": "[NON CONFIGURATO]",
                "stato": "[NON CONFIGURATO]",
            },
            "telegram_cassetto": {
                "percorso_inbox": "Inbox_Telegram",
                "finestra_raggruppamento_sec": 180,
                "stato": "CONFIGURATO",
                "bot_username": "@demo_backoffice_bot",
                "bot_token_env": "TELEGRAM_BOT_TOKEN",
            },
            "cassetto_telegram": {
                "percorso_inbox": "Inbox_Telegram",
                "finestra_raggruppamento_sec": 180,
                "stato": "CONFIGURATO",
                "bot_username": "@demo_backoffice_bot",
                "bot_token_env": "TELEGRAM_BOT_TOKEN",
            },
            "sqlite_db": {
                "percorso": "data/archivio_backoffice.sqlite",
                "stato": "CONFIGURATO",
            },
            "database_sqlite_primario": {
                "percorso": "data/archivio_backoffice.sqlite",
                "stato": "CONFIGURATO",
            },
        },
        "ecosistema_software": {
            "gestionale": "[NON CONFIGURATO]",
            "software_fatturazione_gestionale": "[NON CONFIGURATO]",
            "crm": "[NON CONFIGURATO]",
            "home_banking": "[NON CONFIGURATO]",
            "formato_fatture": ["FatturaPA_XML_1.2.2", "SEPA_pain.001.001.03", "XLSX", "CSV"],
            "tracciati_preferiti": ["FatturaPA_XML_1.2.2", "SEPA_pain.001.001.03", "XLSX", "CSV"],
        },
        "storage_e_percorsi": {
            "archivio_nas": {
                "stato": "CONFIGURATO",
                "percorso": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale",
                "percorso_radice": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale",
                "indice_fts_attivo": True,
            },
            "cartella_documenti_lavoro": "D:/Documenti/Prove Back-Office",
        },
        "consulenti_e_partner": {
            "commercialista": {
                "studio": "Studio Bianchi",
                "referente": "Dott.ssa Laura Bianchi",
                "email": "laura@studiobianchi.it",
                "stato": "CONFIGURATO",
                "note": "Consulente fiscale fiduciario",
            }
        },
        "veicoli_e_mobilita": {
            "scooter_personale": {
                "tipo": "Scooter",
                "targa": "AB12345",
                "note": "Mezzo per trasferte operative",
            }
        },
    }


class TestQuickbootAzienda(unittest.TestCase):
    """Test suite per la procedura SYS-000 (schema v2.0 + compatibilità v1.0)."""

    @classmethod
    def setUpClass(cls):
        """Verifica la presenza dei file Engine fondamentali prima dei test."""
        assert MANAGER_SCRIPT.exists(), f"quickboot_manager.py mancante in {MANAGER_SCRIPT}"
        assert SCHEMA_PATH.exists(), f"config_schema.json mancante in {SCHEMA_PATH}"
        assert TEMPLATE_PATH.exists(), f"profilo_azienda.template.json mancante in {TEMPLATE_PATH}"

    def setUp(self):
        """Crea un ambiente temporaneo isolato basato sul template canonico v2.0."""
        self.temp_dir = tempfile.mkdtemp(prefix="quickboot_test_")
        self.extra_temp_dirs = []
        self.temp_profile = Path(self.temp_dir) / "profilo_azienda.json"
        self.temp_md = Path(self.temp_dir) / "PROFILO_AZIENDA.md"
        shutil.copy2(TEMPLATE_PATH, self.temp_profile)
        subprocess.run(
            [
                sys.executable,
                str(MANAGER_SCRIPT),
                "regenerate-md",
                "--profile",
                str(self.temp_profile),
                "--md",
                str(self.temp_md),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )

    def tearDown(self):
        """Pulisce gli ambienti temporanei."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        for d in self.extra_temp_dirs:
            shutil.rmtree(d, ignore_errors=True)

    # --------------------------------------------------------------------------
    # 1. TEST COMANDO STATUS & SHOW (CLI & JSON)
    # --------------------------------------------------------------------------
    def test_01_status_cli_text(self):
        """Verifica che 'status' restituisca il report testuale a 2 sezioni con exit code 0."""
        cmd = [sys.executable, str(MANAGER_SCRIPT), "status", "--profile", str(self.temp_profile)]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"Errore status CLI: {res.stderr}")
        out = res.stdout
        self.assertIn("SEZIONE 1: RIEPILOGO PROFILO AZIENDALE", out)
        self.assertIn("SEZIONE 2: DIAGNOSTICA TECNICA & DISCOVERY", out)
        self.assertIn("Stato Onboarding", out)
        self.assertIn("Canali e Fonti", out)

    def test_02_status_cli_json(self):
        """Verifica che 'status --json' restituisca un payload strutturato conforme."""
        cmd = [sys.executable, str(MANAGER_SCRIPT), "status", "--profile", str(self.temp_profile), "--json"]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"Errore status JSON: {res.stderr}")
        data = json.loads(res.stdout)
        self.assertEqual(data["schema_version"], "2.0")
        self.assertIn("overall_status", data)
        self.assertIn("completion_percentage", data)
        self.assertIn("domain_checks", data)
        self.assertIn("missing_domains", data)
        self.assertIsInstance(data["completion_percentage"], (int, float))

    # --------------------------------------------------------------------------
    # 2. TEST CHECK-DOMAIN & LAZY-DISCOVERY
    # --------------------------------------------------------------------------
    def test_03_check_domain_configured(self):
        """Verifica check-domain per canale configurato (email, calendario)."""
        for field, val in [
            ("canali_comunicazione.email_ordinaria.indirizzo_primario", "info@azienda.it"),
            ("canali_comunicazione.calendario_primario.account", "calendario@azienda.it"),
        ]:
            subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "set",
                    "--field", field, "--value", val,
                    "--profile", str(self.temp_profile), "--md", str(self.temp_md),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )

        cmd = [sys.executable, str(MANAGER_SCRIPT), "check-domain", "email", "--profile", str(self.temp_profile)]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["configured"])
        self.assertIsNone(data["lazy_footer_note"])

        cmd_cal = [sys.executable, str(MANAGER_SCRIPT), "check-domain", "calendario", "--profile", str(self.temp_profile)]
        res_cal = subprocess.run(cmd_cal, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res_cal.returncode, 0)
        data_cal = json.loads(res_cal.stdout)
        self.assertTrue(data_cal["configured"])

    def test_04_check_domain_unconfigured_lazy_note(self):
        """Verifica check-domain per canale non configurato (pec, scansioni) e generazione lazy_footer_note."""
        fresh_profile = Path(self.temp_dir) / "fresh_template.json"
        shutil.copy2(TEMPLATE_PATH, fresh_profile)
        for dom, expected_kw in [("pec", "PEC"), ("scansioni", "Scansioni")]:
            cmd = [sys.executable, str(MANAGER_SCRIPT), "check-domain", dom, "--profile", str(fresh_profile)]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertFalse(data["configured"])
            self.assertIsNotNone(data["lazy_footer_note"])
            self.assertIn("SYS-000", data["lazy_footer_note"])
            self.assertIn(expected_kw, data["lazy_footer_note"])

    # --------------------------------------------------------------------------
    # 3. TEST SET ATOMICO (CANONICO v2 + ALIAS v1), VALIDAZIONE & MD
    # --------------------------------------------------------------------------
    def test_05_set_valid_iban_canonical_and_v1_alias_no_duplicates(self):
        """Verifica accettazione IBAN valido sia via path canonico v2 sia via alias v1 senza creare duplicati."""
        valid_iban = "IT60X0542811101000000123456"
        # 1. Scrittura tramite alias v1 -> deve scrivere SOLO su coordinate_bancarie.iban_principali[0].iban
        cmd_v1 = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "anagrafica.iban_principale",
            "--value", valid_iban,
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res = subprocess.run(cmd_v1, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"set fallito: {res.stderr}")
        data = json.loads(res.stdout)
        self.assertTrue(data["success"])
        self.assertEqual(data["field"], "coordinate_bancarie.iban_principali[0].iban")
        self.assertEqual(data["value"], valid_iban)

        saved = json.loads(self.temp_profile.read_text(encoding="utf-8"))
        self.assertNotIn("iban_principale", saved["anagrafica"])
        self.assertNotIn("iban_principali", saved["anagrafica"])
        self.assertEqual(saved["coordinate_bancarie"]["iban_principali"][0]["iban"], valid_iban)
        self.assertEqual(saved["coordinate_bancarie"]["iban_principali"][0]["abi"], "05428")
        self.assertEqual(saved["coordinate_bancarie"]["iban_principali"][0]["cab"], "11101")
        self.assertEqual(saved["coordinate_bancarie"]["iban_principali"][0]["cin"], "X")

        # 2. Aggiornamento campo collegato via path canonico v2 (non deve scattare validazione IBAN su .banca)
        cmd_banca = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "coordinate_bancarie.iban_principali[0].banca",
            "--value", "Intesa Sanpaolo",
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res_banca = subprocess.run(cmd_banca, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res_banca.returncode, 0, f"set banca fallito: {res_banca.stderr}")
        saved2 = json.loads(self.temp_profile.read_text(encoding="utf-8"))
        self.assertEqual(saved2["coordinate_bancarie"]["iban_principali"][0]["banca"], "Intesa Sanpaolo")

        # Verifica rigenerazione Markdown
        md_text = self.temp_md.read_text(encoding="utf-8")
        self.assertIn(valid_iban, md_text)
        self.assertIn("Intesa Sanpaolo", md_text)

    def test_06_set_invalid_iban_rejected(self):
        """Verifica il rifiuto categorico di un IBAN matematicamente non valido."""
        invalid_iban = "IT00X9999999999999999999999"
        cmd = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "coordinate_bancarie.iban_principali[0].iban",
            "--value", invalid_iban,
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(res.returncode, 0, "Dovrebbe fallire con codice non-zero su IBAN invalido")
        self.assertIn("Validazione IBAN fallita", res.stderr)

    def test_07_set_valid_and_invalid_piva(self):
        """Verifica validazione Partita IVA (Luhn ministeriale)."""
        valid_piva = "02468135799"
        cmd_ok = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "anagrafica.partita_iva",
            "--value", valid_piva,
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res_ok = subprocess.run(cmd_ok, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res_ok.returncode, 0)

        invalid_piva = "02468135792"
        cmd_ko = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "anagrafica.partita_iva",
            "--value", invalid_piva,
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res_ko = subprocess.run(cmd_ko, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(res_ko.returncode, 0)
        self.assertIn("Validazione Partita IVA fallita", res_ko.stderr)

    def test_08_set_valid_and_invalid_codice_fiscale(self):
        """Verifica validazione Codice Fiscale (16 caratteri con CIN Agenzia Entrate)."""
        valid_cf = "RSSMRA80A01H501U"
        cmd_ok = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "anagrafica.codice_fiscale",
            "--value", valid_cf,
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res_ok = subprocess.run(cmd_ok, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res_ok.returncode, 0)

        invalid_cf = "RSSMRA80A01H501Z"
        cmd_ko = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "anagrafica.codice_fiscale",
            "--value", invalid_cf,
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res_ko = subprocess.run(cmd_ko, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(res_ko.returncode, 0)
        self.assertIn("Validazione Codice Fiscale fallita", res_ko.stderr)

    def test_09_set_pec_updates_status_and_discovery(self):
        """Verifica che impostando la PEC il canale diventi CONFIGURATO e check-domain risponda True."""
        cmd = [
            sys.executable, str(MANAGER_SCRIPT), "set",
            "--field", "canali_comunicazione.pec.indirizzo",
            "--value", "amm@pec.azienda.it",
            "--profile", str(self.temp_profile),
            "--md", str(self.temp_md),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0)

        cmd_check = [sys.executable, str(MANAGER_SCRIPT), "check-domain", "pec", "--profile", str(self.temp_profile)]
        res_check = subprocess.run(cmd_check, capture_output=True, text=True, encoding="utf-8")
        data = json.loads(res_check.stdout)
        self.assertTrue(data["configured"])
        self.assertIsNone(data["lazy_footer_note"])

    # --------------------------------------------------------------------------
    # 4. TEST SCHEMA VALIDATION (JSON SCHEMA DRAFT 7 v2.0)
    # --------------------------------------------------------------------------
    def test_10_schema_conformance(self):
        """Verifica conformità Draft 7 v2.0 su template, profilo migrato in temp dir e (se v2.0) profilo live."""
        try:
            import jsonschema
        except ImportError:
            self.skipTest("Modulo jsonschema non disponibile nell'ambiente")

        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        template_profile = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
        jsonschema.validate(instance=template_profile, schema=schema)

        # Verifica che anche un profilo migrato da v1.0 in temp dir rispetti strict v2.0
        v1_path = Path(self.temp_dir) / "v1_for_schema.json"
        v1_md = Path(self.temp_dir) / "v1_for_schema.md"
        v1_path.write_text(json.dumps(_realistic_v1_profile_fixture(), indent=2, ensure_ascii=False), encoding="utf-8")
        res_mig = subprocess.run(
            [
                sys.executable, str(MANAGER_SCRIPT), "migrate-v2",
                "--profile", str(v1_path),
                "--md", str(v1_md),
                "--profile-slug", "demo-schema",
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_mig.returncode, 0, f"migrate-v2 fallito: {res_mig.stderr}")
        migrated_profile = json.loads(v1_path.read_text(encoding="utf-8"))
        jsonschema.validate(instance=migrated_profile, schema=schema)

        # Sul profilo live: valida strict se già v2.0, tollera v1.0 pre-migrazione
        if PROFILE_PATH.exists():
            live_profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            is_live_v2 = isinstance(live_profile.get("meta"), dict) and str(live_profile["meta"].get("schema_version", "")).startswith("2.")
            if is_live_v2:
                jsonschema.validate(instance=live_profile, schema=schema)

    # --------------------------------------------------------------------------
    # 5. TEST DUAL-REPO FRATELLI, BACKOFFICE_USER_DIR & AUTO-INIT
    # --------------------------------------------------------------------------
    def test_11_auto_init_empty_sibling_dual_repo(self):
        """Verifica l'auto-inizializzazione di profilo v2.0 e MD su un repo utente fratello vuoto."""
        dual_parent = Path(self.temp_dir) / "dual_repo_workspace"
        engine_dir = dual_parent / "back-office-agents-suite"
        user_dir = dual_parent / "back-office-utente-demo"

        (engine_dir / "tools").mkdir(parents=True, exist_ok=True)
        (engine_dir / "config").mkdir(parents=True, exist_ok=True)
        sys000_dir = engine_dir / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda"
        sys000_dir.mkdir(parents=True, exist_ok=True)

        (engine_dir / "tools" / "__init__.py").write_text("", encoding="utf-8")
        shutil.copy2(ENGINE_ROOT / "tools" / "workspace_paths.py", engine_dir / "tools" / "workspace_paths.py")
        sepa_val = ENGINE_ROOT / "tools" / "sepa_validators.py"
        if sepa_val.exists():
            shutil.copy2(sepa_val, engine_dir / "tools" / "sepa_validators.py")
        shutil.copy2(TEMPLATE_PATH, engine_dir / "config" / "profilo_azienda.template.json")
        shutil.copy2(MANAGER_SCRIPT, sys000_dir / "quickboot_manager.py")
        shutil.copy2(SCRIPT_DIR / "PROCEDURA.md", sys000_dir / "PROCEDURA.md")

        user_dir.mkdir(parents=True, exist_ok=True)
        (user_dir / ".backoffice-user.json").write_text("{}", encoding="utf-8")

        clean_env = os.environ.copy()
        clean_env.pop("BACKOFFICE_USER_DIR", None)
        clean_env.pop("BACKOFFICE_ENGINE_DIR", None)
        clean_env.pop("PYTHONPATH", None)

        res_status = subprocess.run(
            [sys.executable, str(sys000_dir / "quickboot_manager.py"), "status", "--json"],
            cwd=str(engine_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_status.returncode, 0, f"status fallito su dual-repo: {res_status.stderr}")

        auto_json = user_dir / "config" / "profilo_azienda.json"
        auto_md = user_dir / "config" / "PROFILO_AZIENDA.md"
        self.assertTrue(auto_json.is_file(), "profilo_azienda.json non auto-inizializzato nel repo fratello")
        self.assertTrue(auto_md.is_file(), "PROFILO_AZIENDA.md non auto-generato nel repo fratello")
        self.assertFalse((engine_dir / "utente").exists(), "Non deve creare ./utente/ in modalità Dual-Repo")

        self.assertEqual(
            json.loads(auto_json.read_text(encoding="utf-8")),
            json.loads(TEMPLATE_PATH.read_text(encoding="utf-8")),
        )

        md_text = auto_md.read_text(encoding="utf-8")
        self.assertIn(
            "[`Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md`](../../back-office-agents-suite/Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md)",
            md_text,
        )
        self.assertIn("back-office-utente-demo/config/profilo_azienda.json", md_text)

        valid_iban = "IT60X0542811101000000123456"
        res_set = subprocess.run(
            [
                sys.executable,
                str(sys000_dir / "quickboot_manager.py"),
                "set",
                "--field",
                "anagrafica.iban_principale",
                "--value",
                valid_iban,
            ],
            cwd=str(engine_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_set.returncode, 0, f"set fallito su dual-repo: {res_set.stderr}")
        updated = json.loads(auto_json.read_text(encoding="utf-8"))
        self.assertEqual(updated["coordinate_bancarie"]["iban_principali"][0]["iban"], valid_iban)
        self.assertNotIn("iban_principale", updated["anagrafica"])
        self.assertTrue((user_dir / "config" / "profilo_azienda.json.bak").is_file())
        self.assertIn(valid_iban, auto_md.read_text(encoding="utf-8"))

    def test_12_backoffice_user_dir_env_auto_init(self):
        """Verifica auto-inizializzazione con BACKOFFICE_USER_DIR e link portabile."""
        env_user_dir = Path(tempfile.mkdtemp(prefix="env_user_dir_test_"))
        self.extra_temp_dirs.append(env_user_dir)

        env = os.environ.copy()
        env["BACKOFFICE_USER_DIR"] = str(env_user_dir)

        res = subprocess.run(
            [sys.executable, str(MANAGER_SCRIPT), "status", "--json"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res.returncode, 0, f"status con BACKOFFICE_USER_DIR fallito: {res.stderr}")

        auto_json = env_user_dir / "config" / "profilo_azienda.json"
        auto_md = env_user_dir / "config" / "PROFILO_AZIENDA.md"
        self.assertTrue(auto_json.is_file())
        self.assertTrue(auto_md.is_file())

        self.assertEqual(
            json.loads(auto_json.read_text(encoding="utf-8")),
            json.loads(TEMPLATE_PATH.read_text(encoding="utf-8")),
        )

        md_text = auto_md.read_text(encoding="utf-8")
        match = re.search(
            r"\[`?Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA\.md`?\]\(([^)]+)\)",
            md_text,
        )
        self.assertIsNotNone(match, "Link a PROCEDURA.md mancante in PROFILO_AZIENDA.md")
        link = match.group(1)
        expected_proc = (SCRIPT_DIR / "PROCEDURA.md").resolve()
        if link.startswith("file:///"):
            self.assertEqual(link, expected_proc.as_uri())
        else:
            self.assertEqual((auto_md.parent / link).resolve(), expected_proc)

    def test_13_cli_user_root_override(self):
        """Verifica il flag --user-root su status, set, check-domain e regenerate-md."""
        cli_user_dir = Path(self.temp_dir) / "cli_user_root_demo"
        cli_user_dir.mkdir(parents=True, exist_ok=True)

        res_status = subprocess.run(
            [sys.executable, str(MANAGER_SCRIPT), "status", "--user-root", str(cli_user_dir), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_status.returncode, 0, f"status --user-root fallito: {res_status.stderr}")
        self.assertTrue((cli_user_dir / "config" / "profilo_azienda.json").is_file())
        self.assertTrue((cli_user_dir / "config" / "PROFILO_AZIENDA.md").is_file())

        res_set = subprocess.run(
            [
                sys.executable,
                str(MANAGER_SCRIPT),
                "set",
                "--field",
                "anagrafica.partita_iva",
                "--value",
                "02468135799",
                "--user-root",
                str(cli_user_dir),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_set.returncode, 0, f"set --user-root fallito: {res_set.stderr}")

        res_check = subprocess.run(
            [sys.executable, str(MANAGER_SCRIPT), "check-domain", "piva", "--user-root", str(cli_user_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_check.returncode, 0, f"check-domain --user-root fallito: {res_check.stderr}")
        self.assertTrue(json.loads(res_check.stdout)["configured"])

        res_regen = subprocess.run(
            [sys.executable, str(MANAGER_SCRIPT), "regenerate-md", "--user-root", str(cli_user_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res_regen.returncode, 0, f"regenerate-md --user-root fallito: {res_regen.stderr}")
        self.assertIn("02468135799", (cli_user_dir / "config" / "PROFILO_AZIENDA.md").read_text(encoding="utf-8"))

    # --------------------------------------------------------------------------
    # 6. TEST COMANDO SHOW, ALIAS REMAP SENZA DUPLICATI & MIGRATE-V2
    # --------------------------------------------------------------------------
    def test_14_show_cli_text_and_json(self):
        """Verifica il comando 'show' in formato testuale e '--json'."""
        res_json = subprocess.run(
            [sys.executable, str(MANAGER_SCRIPT), "show", "--profile", str(self.temp_profile), "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_json.returncode, 0, f"show --json fallito: {res_json.stderr}")
        payload = json.loads(res_json.stdout)
        self.assertEqual(payload["meta"]["schema_version"], "2.0")
        self.assertIn("coordinate_bancarie", payload)
        self.assertIn("archivi_e_integrazioni", payload)
        self.assertNotIn("percorsi_locali", payload)
        self.assertEqual(
            payload["canali_comunicazione"]["telegram"]["percorso_inbox"],
            "runtime://inbox_telegram",
        )

        res_txt = subprocess.run(
            [sys.executable, str(MANAGER_SCRIPT), "show", "--profile", str(self.temp_profile)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_txt.returncode, 0, f"show text fallito: {res_txt.stderr}")
        self.assertIn("PROFILO AZIENDALE (schema v2.0)", res_txt.stdout)
        self.assertIn("[COORDINATE BANCARIE]", res_txt.stdout)
        self.assertIn("[PERCORSI LOCALI]", res_txt.stdout)

    def test_15_set_field_v1_alias_remap_zero_duplicates(self):
        """Verifica che scrivere su tutti gli alias v1 aggiorni SOLO la chiave canonica v2 (e rediriga percorsi locali su local_machine.json)."""
        alias_writes = [
            ("anagrafica.codice_destinatario_sdi", "M5UXCR1"),
            ("storage_e_percorsi.bacheca_agenti.drive_folder_id", "drv_123"),
            ("fonti_dati_percorsi.telegram_cassetto.bot_username", "@test_bot"),
            ("storage_e_percorsi.cartella_documenti_lavoro", "D:/Documenti/Lavoro"),
            ("fonti_dati_percorsi.rubrica.percorso_file_vcf_o_csv", "user://archivi/rubrica_contatti.json"),
            ("fonti_dati_percorsi.sqlite_db.percorso", "user://data/custom.sqlite"),
            ("ecosistema_software.formato_fatture", "FatturaPA_XML_1.2.2,XLSX"),
        ]
        for field, val in alias_writes:
            res = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "set",
                    "--field", field, "--value", val,
                    "--profile", str(self.temp_profile), "--md", str(self.temp_md),
                ],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res.returncode, 0, f"set {field} fallito: {res.stderr}")

        saved = json.loads(self.temp_profile.read_text(encoding="utf-8"))
        # Verifica valori scritti nei path canonici v2
        self.assertEqual(saved["anagrafica"]["codice_sdi"], "M5UXCR1")
        self.assertEqual(saved["archivi_e_integrazioni"]["bacheca_agenti"]["drive_folder_id"], "drv_123")
        self.assertEqual(saved["archivi_e_integrazioni"]["bacheca_agenti"]["stato"], "CONFIGURATO")
        self.assertEqual(saved["canali_comunicazione"]["telegram"]["bot_username"], "@test_bot")
        self.assertEqual(saved["canali_comunicazione"]["telegram"]["stato"], "CONFIGURATO")
        self.assertEqual(saved["archivi_e_integrazioni"]["rubrica_contatti"], "user://archivi/rubrica_contatti.json")
        self.assertEqual(saved["archivi_e_integrazioni"]["database_sqlite_primario"], "user://data/custom.sqlite")
        self.assertEqual(saved["ecosistema_software"]["formati_preferiti"], ["FatturaPA_XML_1.2.2", "XLSX"])

        # Il percorso locale è stato rediretto in config/local_machine.json senza sporcare profilo_azienda.json
        local_cfg_path = Path(self.temp_dir) / "config" / "local_machine.json"
        self.assertTrue(local_cfg_path.is_file(), "local_machine.json non creato dalla redirezione")
        local_cfg = json.loads(local_cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(local_cfg["paths"]["cartella_documenti_lavoro"], "D:/Documenti/Lavoro")

        # Verifica ASSENZA TOTALE di sezioni/chiavi v1 duplicate e di percorsi_locali in profilo_azienda.json
        self.assertNotIn("codice_destinatario_sdi", saved["anagrafica"])
        self.assertNotIn("percorsi_locali", saved)
        self.assertNotIn("storage_e_percorsi", saved)
        self.assertNotIn("fonti_dati_percorsi", saved)
        self.assertNotIn("formato_fatture", saved["ecosistema_software"])
        self.assertNotIn("last_updated", saved)
        self.assertNotIn("onboarding_status", saved)

    def test_16_migrate_v2_realistic_fixture_dry_run_and_idempotency(self):
        """Collauda migrate-v2 su fixture v1 realistica: dry-run, clean-demo, .bak, estrazione, idempotenza e --no-clean-demo."""
        v1_path = Path(self.temp_dir) / "legacy_v1.json"
        v1_md = Path(self.temp_dir) / "legacy_v1.md"
        v1_raw_text = json.dumps(_realistic_v1_profile_fixture(), indent=2, ensure_ascii=False)
        v1_path.write_text(v1_raw_text, encoding="utf-8")
        v1_md.write_text("# Old v1 MD\n", encoding="utf-8")

        # 1. Dry-run: nessuna scrittura su disco, ma report completo
        res_dry = subprocess.run(
            [
                sys.executable, str(MANAGER_SCRIPT), "migrate-v2",
                "--profile", str(v1_path),
                "--md", str(v1_md),
                "--profile-slug", "demo-studio",
                "--dry-run",
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_dry.returncode, 0, f"migrate-v2 --dry-run fallito: {res_dry.stderr}")
        dry_data = json.loads(res_dry.stdout)
        self.assertTrue(dry_data["dry_run"])
        self.assertFalse(dry_data["already_v2"])
        self.assertEqual(v1_path.read_text(encoding="utf-8"), v1_raw_text)
        self.assertEqual(v1_md.read_text(encoding="utf-8"), "# Old v1 MD\n")
        self.assertIn("consulenti_e_partner", dry_data["extracted_for_archivi"])
        self.assertIn("veicoli_e_mobilita", dry_data["extracted_for_archivi"])
        self.assertGreaterEqual(len(dry_data["cleaned_demo_paths"]), 2)

        # 2. Migrazione reale (--clean-demo default True)
        res_mig = subprocess.run(
            [
                sys.executable, str(MANAGER_SCRIPT), "migrate-v2",
                "--profile", str(v1_path),
                "--md", str(v1_md),
                "--profile-slug", "demo-studio",
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_mig.returncode, 0, f"migrate-v2 fallito: {res_mig.stderr}")
        mig_data = json.loads(res_mig.stdout)
        self.assertTrue(mig_data["success"])
        self.assertFalse(mig_data["already_v2"])
        self.assertTrue((Path(self.temp_dir) / "legacy_v1.json.bak").is_file())
        self.assertTrue((Path(self.temp_dir) / "legacy_v1.md.bak").is_file())

        migrated = json.loads(v1_path.read_text(encoding="utf-8"))
        self.assertEqual(migrated["meta"]["schema_version"], "2.0")
        self.assertEqual(migrated["meta"]["profile_slug"], "demo-studio")
        self.assertEqual(migrated["anagrafica"]["codice_sdi"], "N92GLON")
        self.assertEqual(len(migrated["anagrafica"]["codici_ateco"]), 2)
        self.assertEqual(migrated["anagrafica"]["codici_ateco"][0]["codice"], "62.10.00")
        self.assertEqual(len(migrated["coordinate_bancarie"]["iban_principali"]), 1)
        self.assertEqual(migrated["coordinate_bancarie"]["iban_principali"][0]["iban"], "IT60X0542811101000000123456")
        self.assertEqual(len(migrated["coordinate_bancarie"]["altri_rapporti"]), 1)
        self.assertEqual(migrated["coordinate_bancarie"]["altri_rapporti"][0]["tipo"], "libretto_postale")
        self.assertEqual(migrated["coordinate_bancarie"]["altri_rapporti"][0]["numero"], "43793991")
        self.assertEqual(migrated["canali_comunicazione"]["email_accounts"][0]["alias"], "netsons_demo")
        self.assertEqual(migrated["canali_comunicazione"]["telegram"]["bot_username"], "@demo_backoffice_bot")
        self.assertEqual(migrated["canali_comunicazione"]["telegram"]["users_file"], "user://config/telegram_users.json")
        self.assertEqual(migrated["archivi_e_integrazioni"]["rubrica_contatti"], "user://archivi/rubrica_contatti.json")
        self.assertEqual(migrated["archivi_e_integrazioni"]["database_sqlite_primario"], "user://data/archivio_backoffice.sqlite")
        self.assertEqual(migrated["percorsi_locali"]["cartella_documenti_lavoro"], "D:/Documenti/Prove Back-Office")
        self.assertEqual(migrated["percorsi_locali"]["archivio_nas"]["percorso"], "[NON CONFIGURATO]")
        self.assertFalse(migrated["percorsi_locali"]["archivio_nas"]["indice_fts_attivo"])
        self.assertNotIn("consulenti_e_partner", migrated)
        self.assertNotIn("veicoli_e_mobilita", migrated)

        # Verifica MD rigenerato 1:1 (zero path assoluti Windows nel Markdown portabile)
        md_text = v1_md.read_text(encoding="utf-8")
        self.assertIn("N92GLON", md_text)
        self.assertIn("43793991", md_text)
        self.assertNotIn("D:/Documenti/Prove Back-Office", md_text)
        self.assertIn("work://", md_text)
        self.assertIn("nas://", md_text)
        self.assertIn("runtime://", md_text)
        self.assertIn("@demo_backoffice_bot", md_text)

        # 3. Idempotenza: seconda esecuzione migrate-v2 su profilo già v2.0
        res_mig2 = subprocess.run(
            [
                sys.executable, str(MANAGER_SCRIPT), "migrate-v2",
                "--profile", str(v1_path),
                "--md", str(v1_md),
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_mig2.returncode, 0, f"seconda migrate-v2 fallita: {res_mig2.stderr}")
        mig2_data = json.loads(res_mig2.stdout)
        self.assertTrue(mig2_data["already_v2"])
        migrated_after = json.loads(v1_path.read_text(encoding="utf-8"))
        # Confronta ignorando updated_at (può avanzare di 1 secondo)
        migrated_cmp1 = dict(migrated)
        migrated_cmp2 = dict(migrated_after)
        migrated_cmp1["meta"] = {k: v for k, v in migrated["meta"].items() if k != "updated_at"}
        migrated_cmp2["meta"] = {k: v for k, v in migrated_after["meta"].items() if k != "updated_at"}
        self.assertEqual(migrated_cmp1, migrated_cmp2)

        # 4. --no-clean-demo preserva i path Demo_Sandbox_AB se esplicitamente richiesto
        v1_keep = Path(self.temp_dir) / "legacy_keep_demo.json"
        v1_keep_md = Path(self.temp_dir) / "legacy_keep_demo.md"
        v1_keep.write_text(v1_raw_text, encoding="utf-8")
        res_keep = subprocess.run(
            [
                sys.executable, str(MANAGER_SCRIPT), "migrate-v2",
                "--profile", str(v1_keep),
                "--md", str(v1_keep_md),
                "--no-clean-demo",
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_keep.returncode, 0, f"migrate-v2 --no-clean-demo fallito: {res_keep.stderr}")
        kept = json.loads(v1_keep.read_text(encoding="utf-8"))
        self.assertIn("Demo_Sandbox_AB", kept["percorsi_locali"]["archivio_nas"]["percorso"])
        self.assertIn("Demo_Sandbox_AB", kept["archivi_e_integrazioni"]["rubrica_contatti"])

    # --------------------------------------------------------------------------
    # 7. TEST FASE 2: MIGRATE-LOCAL-PATHS, LOCAL-PATHS CLI & SET REDIRECT
    # --------------------------------------------------------------------------
    def test_17_migrate_local_paths_dry_run_real_and_idempotency(self):
        """Collauda migrate-local-paths: dry-run, migrazione reale, backup .bak, zero path Windows, archivio_nas null e idempotenza."""
        with tempfile.TemporaryDirectory(prefix="quickboot_mig_lp_") as tmp_user:
            user_root = Path(tmp_user)
            cfg_dir = user_root / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            prof_path = cfg_dir / "profilo_azienda.json"
            md_path = cfg_dir / "PROFILO_AZIENDA.md"
            local_cfg_path = cfg_dir / "local_machine.json"

            # Fixture v2 pre-Fase2 con percorsi_locali + Demo_Sandbox_AB + Inbox_Telegram
            profile_pre = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
            profile_pre["meta"]["profile_slug"] = "demo-fase2"
            profile_pre["anagrafica"]["ragione_sociale"] = "Azienda Fase 2 S.r.l."
            profile_pre["canali_comunicazione"]["telegram"]["percorso_inbox"] = "Inbox_Telegram"
            profile_pre["percorsi_locali"] = {
                "_fase2_note": "Note legacy",
                "cartella_documenti_lavoro": "D:/Documenti/Prove Back-Office",
                "archivio_nas": {
                    "percorso": "D:/Sviluppo/back-office-agents-suite/Demo_Sandbox_AB/Archivio_NAS_Locale",
                    "indice_fts_attivo": True,
                    "stato": "CONFIGURATO",
                },
                "scansioni_inbox": {
                    "percorso": "[NON CONFIGURATO]",
                    "stato": "[NON CONFIGURATO]",
                },
            }
            orig_json_text = json.dumps(profile_pre, indent=2, ensure_ascii=False)
            prof_path.write_text(orig_json_text, encoding="utf-8")
            md_path.write_text("# Old MD with D:/Documenti/Prove Back-Office\n", encoding="utf-8")

            clean_env = os.environ.copy()
            for k in ("BACKOFFICE_WORK_DIR", "BACKOFFICE_NAS_DIR", "BACKOFFICE_SCANSIONI_DIR"):
                clean_env.pop(k, None)

            # 1. Dry-run: nessuna scrittura su disco
            res_dry = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "migrate-local-paths",
                    "--user-root", str(user_root),
                    "--dry-run", "--json",
                ],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_dry.returncode, 0, f"migrate-local-paths --dry-run fallito: {res_dry.stderr}")
            dry_data = json.loads(res_dry.stdout)
            self.assertTrue(dry_data["success"])
            self.assertTrue(dry_data["dry_run"])
            self.assertFalse(dry_data["already_migrated"])
            self.assertFalse(local_cfg_path.exists(), "Dry-run non deve creare local_machine.json")
            self.assertEqual(prof_path.read_text(encoding="utf-8"), orig_json_text)
            self.assertEqual(dry_data["windows_paths_in_json"], [])
            self.assertIsNone(dry_data["local_machine_config"]["paths"]["archivio_nas"])
            self.assertEqual(
                dry_data["local_machine_config"]["paths"]["cartella_documenti_lavoro"],
                "D:/Documenti/Prove Back-Office",
            )

            # 2. Migrazione reale
            res_real = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "migrate-local-paths",
                    "--user-root", str(user_root),
                    "--json",
                ],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_real.returncode, 0, f"migrate-local-paths fallito: {res_real.stderr}")
            real_data = json.loads(res_real.stdout)
            self.assertTrue(real_data["success"])
            self.assertFalse(real_data["already_migrated"])
            self.assertIn("percorsi_locali", real_data["removed_sections"])
            self.assertTrue(real_data["telegram_inbox_updated"])
            self.assertEqual(real_data["windows_paths_in_json"], [])
            self.assertEqual(real_data["windows_paths_in_md"], [])
            self.assertTrue((cfg_dir / "profilo_azienda.json.bak").is_file())
            self.assertTrue((cfg_dir / "PROFILO_AZIENDA.md.bak").is_file())
            self.assertTrue(local_cfg_path.is_file())

            # Verifica contenuto profilo_azienda.json (0 path Windows)
            migrated_text = prof_path.read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\]", migrated_text),
                f"Trovato path Windows in JSON: {migrated_text}",
            )
            migrated_obj = json.loads(migrated_text)
            self.assertNotIn("percorsi_locali", migrated_obj)
            self.assertNotIn("storage_e_percorsi", migrated_obj)
            self.assertNotIn("fonti_dati_percorsi", migrated_obj)
            self.assertEqual(
                migrated_obj["canali_comunicazione"]["telegram"]["percorso_inbox"],
                "runtime://inbox_telegram",
            )

            # Verifica contenuto PROFILO_AZIENDA.md (0 path Windows nel body, mount portabili presenti)
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"(?<!file:///)(?<![A-Za-z0-9_])[A-Za-z]:[/\\]", md_text),
                f"Trovato path Windows in PROFILO_AZIENDA.md:\n{md_text}",
            )
            self.assertIn("work://", md_text)
            self.assertIn("nas://", md_text)
            self.assertIn("runtime://", md_text)
            self.assertIn("config/local_machine.json", md_text)

            # Verifica local_machine.json popolato con archivio_nas: null e scansioni_inbox: null
            local_cfg = json.loads(local_cfg_path.read_text(encoding="utf-8"))
            self.assertTrue(local_cfg["machine_name"])
            self.assertTrue(local_cfg["os"])
            self.assertEqual(local_cfg["paths"]["cartella_documenti_lavoro"], "D:/Documenti/Prove Back-Office")
            self.assertIsNone(local_cfg["paths"]["archivio_nas"])
            self.assertIsNone(local_cfg["paths"]["scansioni_inbox"])

            # Verifica schema Draft 7 sul profilo migrato
            try:
                import jsonschema
                schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
                jsonschema.validate(instance=migrated_obj, schema=schema)
            except ImportError:
                pass

            # Verifica status --json vede work_dir=True e NON segnala nas/scansioni in missing_domains
            res_st = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "status", "--user-root", str(user_root), "--json"],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_st.returncode, 0, f"status dopo migrazione fallito: {res_st.stderr}")
            st_data = json.loads(res_st.stdout)
            self.assertTrue(st_data["domain_checks"]["work_dir"])
            self.assertFalse(st_data["domain_checks"]["nas"])
            self.assertNotIn("nas", st_data["missing_domains"])
            self.assertNotIn("scansioni", st_data["missing_domains"])

            # 3. Idempotenza: seconda esecuzione non perde nulla
            res_second = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "migrate-local-paths",
                    "--user-root", str(user_root),
                    "--json",
                ],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_second.returncode, 0, f"seconda migrate-local-paths fallita: {res_second.stderr}")
            second_data = json.loads(res_second.stdout)
            self.assertTrue(second_data["already_migrated"])
            local_cfg_after = json.loads(local_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(local_cfg_after["paths"]["cartella_documenti_lavoro"], "D:/Documenti/Prove Back-Office")
            self.assertIsNone(local_cfg_after["paths"]["archivio_nas"])
            self.assertIsNone(local_cfg_after["paths"]["scansioni_inbox"])

    def test_18_local_paths_show_and_set(self):
        """Collauda i sottocomandi `local-paths show [--json]` e `local-paths set`."""
        with tempfile.TemporaryDirectory(prefix="quickboot_lp_cli_") as tmp_user:
            user_root = Path(tmp_user)
            clean_env = os.environ.copy()
            for k in ("BACKOFFICE_WORK_DIR", "BACKOFFICE_NAS_DIR", "BACKOFFICE_SCANSIONI_DIR"):
                clean_env.pop(k, None)

            # 1. show iniziale (file non ancora creato)
            res_show0 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "local-paths", "show", "--user-root", str(user_root), "--json"],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_show0.returncode, 0, f"local-paths show iniziale fallito: {res_show0.stderr}")
            st0 = json.loads(res_show0.stdout)
            self.assertFalse(st0["exists"])
            self.assertIsNone(st0["work_dir"])
            self.assertIsNone(st0["nas_dir"])
            self.assertIsNone(st0["scansioni_dir"])
            self.assertIn("drive_mirror", st0)
            self.assertIn("local_machine_path", st0)

            # 2. set di tutti i campi supportati (stringhe, null/none, booleani)
            writes = [
                ("cartella_documenti_lavoro", "D:/Documenti/TestWork", "D:/Documenti/TestWork"),
                ("archivio_nas", "Z:/Archivio_NAS", "Z:/Archivio_NAS"),
                ("archivio_nas", "null", None),
                ("scansioni_inbox", "none", None),
                ("machine_name", "WORKSTATION-QA", "WORKSTATION-QA"),
                ("os", "windows", "windows"),
                ("drive_mirror.enabled", "true", True),
                ("drive_mirror.mode", "gdrive_sync", "gdrive_sync"),
                ("drive_mirror.remote_folder_name", "BackOffice_Work_Mirror", "BackOffice_Work_Mirror"),
                ("drive_mirror.remote_folder_id", "drv_mirror_999", "drv_mirror_999"),
                ("drive_mirror.sync_sqlite", "true", True),
            ]
            for fld, val, expected in writes:
                res_set = subprocess.run(
                    [
                        sys.executable, str(MANAGER_SCRIPT), "local-paths", "set",
                        "--field", fld, "--value", val,
                        "--user-root", str(user_root), "--json",
                    ],
                    env=clean_env,
                    capture_output=True, text=True, encoding="utf-8",
                )
                self.assertEqual(res_set.returncode, 0, f"local-paths set {fld} fallito: {res_set.stderr}")
                out = json.loads(res_set.stdout)
                self.assertTrue(out["success"])
                self.assertEqual(out["value"], expected)

            # 3. show --json e testuale dopo configurazione
            res_show1 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "local-paths", "show", "--user-root", str(user_root), "--json"],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_show1.returncode, 0, f"local-paths show --json fallito: {res_show1.stderr}")
            st1 = json.loads(res_show1.stdout)
            self.assertTrue(st1["exists"])
            self.assertEqual(st1["machine_name"], "WORKSTATION-QA")
            self.assertEqual(st1["os"], "windows")
            self.assertEqual(Path(st1["work_dir"]), Path("D:/Documenti/TestWork"))
            self.assertIsNone(st1["nas_dir"])
            self.assertIsNone(st1["scansioni_dir"])
            self.assertTrue(st1["drive_mirror"]["enabled"])
            self.assertEqual(st1["drive_mirror"]["mode"], "gdrive_sync")
            self.assertEqual(st1["drive_mirror"]["remote_folder_name"], "BackOffice_Work_Mirror")
            self.assertEqual(st1["drive_mirror"]["remote_folder_id"], "drv_mirror_999")
            self.assertTrue(st1["drive_mirror"]["sync_sqlite"])

            res_txt = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "local-paths", "show", "--user-root", str(user_root)],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_txt.returncode, 0)
            self.assertIn("MOUNT & PERCORSI LOCALI", res_txt.stdout)
            self.assertIn("WORKSTATION-QA", res_txt.stdout)

    def test_19_set_field_redirects_local_paths_without_dirtying_profile(self):
        """Verifica che set --field percorsi_locali.* scriva in config/local_machine.json senza sporcare profilo_azienda.json."""
        with tempfile.TemporaryDirectory(prefix="quickboot_redir_") as tmp_user:
            user_root = Path(tmp_user)
            cfg_dir = user_root / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            prof_path = cfg_dir / "profilo_azienda.json"
            md_path = cfg_dir / "PROFILO_AZIENDA.md"
            local_cfg_path = cfg_dir / "local_machine.json"
            shutil.copy2(TEMPLATE_PATH, prof_path)

            clean_env = os.environ.copy()
            for k in ("BACKOFFICE_WORK_DIR", "BACKOFFICE_NAS_DIR", "BACKOFFICE_SCANSIONI_DIR"):
                clean_env.pop(k, None)

            # 1. set percorsi_locali.cartella_documenti_lavoro
            res1 = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "set",
                    "--field", "percorsi_locali.cartella_documenti_lavoro",
                    "--value", "D:/Documenti/Clienti_Test",
                    "--user-root", str(user_root),
                ],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res1.returncode, 0, f"set percorsi_locali.cartella_documenti_lavoro fallito: {res1.stderr}")
            out1 = json.loads(res1.stdout)
            self.assertTrue(out1["success"])
            self.assertEqual(out1["redirected_to"], "config/local_machine.json")
            self.assertEqual(out1["value"], "D:/Documenti/Clienti_Test")

            # 2. set percorsi_locali.archivio_nas -> path reale e poi null
            res2 = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "set",
                    "--field", "percorsi_locali.archivio_nas",
                    "--value", "Z:/NAS_Ufficio",
                    "--user-root", str(user_root),
                ],
                env=clean_env,
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res2.returncode, 0, f"set percorsi_locali.archivio_nas fallito: {res2.stderr}")
            self.assertEqual(json.loads(res2.stdout)["value"], "Z:/NAS_Ufficio")

            local_cfg = json.loads(local_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(local_cfg["paths"]["cartella_documenti_lavoro"], "D:/Documenti/Clienti_Test")
            self.assertEqual(local_cfg["paths"]["archivio_nas"], "Z:/NAS_Ufficio")

            # Verifica profilo_azienda.json e PROFILO_AZIENDA.md 100% privi di percorsi_locali e path Windows
            prof_text = prof_path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\]", prof_text))
            prof_obj = json.loads(prof_text)
            self.assertNotIn("percorsi_locali", prof_obj)
            self.assertNotIn("storage_e_percorsi", prof_obj)

            md_text = md_path.read_text(encoding="utf-8")
            self.assertNotIn("D:/Documenti/Clienti_Test", md_text)
            self.assertNotIn("Z:/NAS_Ufficio", md_text)
            self.assertIn("work://", md_text)

    def test_20_work_sources_schema_markdown_and_local_machine_defaults(self):
        """Verifica schema Draft 7 per work_sources[] (popolato e assente), rendering MD portabile e default workspace_paths."""
        from tools.workspace_paths import (
            get_drive_mirror_health_path,
            get_drive_mirror_log_path,
            load_local_machine_config,
        )

        with tempfile.TemporaryDirectory(prefix="quickboot_work_sources_") as tmp_user:
            user_root = Path(tmp_user)
            cfg_dir = user_root / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            prof_path = cfg_dir / "profilo_azienda.json"
            md_path = cfg_dir / "PROFILO_AZIENDA.md"

            # 1. Validazione Draft 7: profilo v2 CON work_sources[] popolato e SENZA work_sources (retrocompatibilità)
            profile_with_ws = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
            profile_with_ws["meta"]["profile_slug"] = "demo-work-sources"
            profile_with_ws["archivi_e_integrazioni"]["work_sources"] = [
                {
                    "id": "work_docs",
                    "label": "Documenti Operativi Ufficio",
                    "description": "Cartella preventivi e contratti",
                    "remote_folder_name": "BackOffice_Work_Docs",
                    "remote_folder_id": "1AbCdEfGhIjKlMnOpQrStUv",
                    "max_file_mb": 25,
                    "extensions_profile": "office",
                    "allowed_extensions": [".docx", ".xlsx", ".pdf"],
                    "include_sqlite": True,
                },
                {
                    "id": "archivio_fatture",
                    "label": "Fatture Fornitori",
                    "remote_folder_name": "BackOffice_Fatture",
                    "remote_folder_id": "",
                    "max_file_mb": 50,
                    "extensions_profile": "all",
                    "include_sqlite": False,
                },
            ]

            profile_without_ws = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
            profile_without_ws["archivi_e_integrazioni"].pop("work_sources", None)

            try:
                import jsonschema
                schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
                jsonschema.validate(instance=profile_with_ws, schema=schema)
                jsonschema.validate(instance=profile_without_ws, schema=schema)

                # Verifica rifiuto proprietà non consentite in work_sources item
                invalid_profile = json.loads(json.dumps(profile_with_ws))
                invalid_profile["archivi_e_integrazioni"]["work_sources"][0]["local_path"] = "D:\\Segreto"
                with self.assertRaises(jsonschema.ValidationError):
                    jsonschema.validate(instance=invalid_profile, schema=schema)
            except ImportError:
                pass

            # 2. Rendering generate_markdown() con work_sources[] popolato -> zero path assoluti Windows
            prof_path.write_text(json.dumps(profile_with_ws, indent=2, ensure_ascii=False), encoding="utf-8")
            res_regen = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "regenerate-md", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_regen.returncode, 0, f"regenerate-md con work_sources fallito: {res_regen.stderr}")
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("| ID | Etichetta | Cartella Drive | Max MB | Profilo Estensioni | Stato Remoto |", md_text)
            self.assertIn("`work_docs`", md_text)
            self.assertIn("Documenti Operativi Ufficio", md_text)
            self.assertIn("BackOffice_Work_Docs", md_text)
            self.assertIn("`25 MB`", md_text)
            self.assertIn("`office`", md_text)
            self.assertIn("CONFIGURATO", md_text)
            self.assertIn("`archivio_fatture`", md_text)
            self.assertIn("PENDENTE", md_text)
            self.assertIsNone(
                re.search(r"(?<!file:///)(?<![A-Za-z0-9_])[A-Za-z]:[/\\]", md_text),
                f"Trovato path assoluto Windows in PROFILO_AZIENDA.md:\n{md_text}",
            )

            # 3. Rendering con work_sources vuoto -> messaggio compatto
            prof_empty = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
            prof_path.write_text(json.dumps(prof_empty, indent=2, ensure_ascii=False), encoding="utf-8")
            res_empty = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "regenerate-md", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_empty.returncode, 0, f"regenerate-md work_sources vuoto fallito: {res_empty.stderr}")
            self.assertIn(
                "Nessuna sorgente documentale cloud configurata (usa SYS-007 / drive_mirror_setup.py)",
                md_path.read_text(encoding="utf-8"),
            )

            # 4. Verifica preservazione work_sources in migrate-v2 e migrate-local-paths
            prof_path.write_text(json.dumps(profile_with_ws, indent=2, ensure_ascii=False), encoding="utf-8")
            res_mv2 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "migrate-v2", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_mv2.returncode, 0, f"migrate-v2 con work_sources fallito: {res_mv2.stderr}")
            after_mv2 = json.loads(prof_path.read_text(encoding="utf-8"))
            self.assertEqual(
                after_mv2["archivi_e_integrazioni"]["work_sources"],
                profile_with_ws["archivi_e_integrazioni"]["work_sources"],
            )

            res_mlp = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "migrate-local-paths", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_mlp.returncode, 0, f"migrate-local-paths con work_sources fallito: {res_mlp.stderr}")
            after_mlp = json.loads(prof_path.read_text(encoding="utf-8"))
            self.assertEqual(
                after_mlp["archivi_e_integrazioni"]["work_sources"],
                profile_with_ws["archivi_e_integrazioni"]["work_sources"],
            )

            # 5. Verifica workspace_paths merge non distruttivo e helper runtime drive_mirror
            local_cfg_path = cfg_dir / "local_machine.json"
            local_cfg_path.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "machine_name": "PC-TEST",
                        "drive_mirror": {"enabled": True, "mode": "api_mirror"},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            loaded_cfg = load_local_machine_config(user_root=user_root, engine_root=ENGINE_ROOT)
            dm = loaded_cfg["drive_mirror"]
            self.assertTrue(dm["enabled"])
            self.assertEqual(dm["mode"], "api_mirror")
            self.assertFalse(dm["scheduler_enabled"])
            self.assertEqual(dm["interval_minutes"], 10)
            self.assertEqual(dm["task_name"], "AntigravityDriveMirror")
            self.assertEqual(dm["sources"], {})
            self.assertEqual(
                get_drive_mirror_health_path(user_root=user_root, engine_root=ENGINE_ROOT),
                (user_root / "runtime" / "drive_mirror_health.json").resolve(),
            )
            self.assertEqual(
                get_drive_mirror_log_path(user_root=user_root, engine_root=ENGINE_ROOT),
                (user_root / "runtime" / "drive_mirror.log").resolve(),
            )

    # --------------------------------------------------------------------------
    # 8. TEST SMARTPHONE ANDROID OPZIONALE (ASSENTE DI DEFAULT)
    # --------------------------------------------------------------------------
    def test_21_smartphone_android_optional_profile_schema_and_md(self):
        """Verifica che smartphone_android sia opzionale (assente di default) e si integri pulitamente in schema, MD, status, show e migrazioni."""
        with tempfile.TemporaryDirectory(prefix="quickboot_android_") as tmp_user:
            user_root = Path(tmp_user)
            cfg_dir = user_root / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            prof_path = cfg_dir / "profilo_azienda.json"
            md_path = cfg_dir / "PROFILO_AZIENDA.md"
            shutil.copy2(TEMPLATE_PATH, prof_path)

            # 1. Default: smartphone_android assente da JSON, template, MD, status e missing_domains
            tpl_obj = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
            self.assertNotIn("smartphone_android", tpl_obj["archivi_e_integrazioni"])

            res_st0 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "status", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_st0.returncode, 0, f"status iniziale fallito: {res_st0.stderr}")
            st0 = json.loads(res_st0.stdout)
            self.assertNotIn("smartphone_android", st0["missing_domains"])
            self.assertIn("smartphone_android", st0["optional_domains"])
            self.assertFalse(st0["domain_checks"]["smartphone_android"])
            pct_before = st0["completion_percentage"]

            res_st0_txt = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "status", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertNotIn("Smartphone Android", res_st0_txt.stdout)

            res_cd0 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "check-domain", "android", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_cd0.returncode, 0)
            self.assertFalse(json.loads(res_cd0.stdout)["configured"])

            subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "regenerate-md", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertNotIn("Smartphone Android Collegato", md_path.read_text(encoding="utf-8"))

            # 2. Configurazione tramite set-android-device
            res_set = subprocess.run(
                [
                    sys.executable, str(MANAGER_SCRIPT), "set-android-device",
                    "--brand", "samsung",
                    "--model", "SM-A256B",
                    "--android-version", "16",
                    "--usb-serial", "R58X123ABC",
                    "--transport", "wireless",
                    "--connection-mode", "hotspot_tcpip",
                    "--tcpip-port", "5555",
                    "--last-endpoint", "10.166.217.192:5555",
                    "--notes", "Telefono principale",
                    "--user-root", str(user_root),
                    "--json",
                ],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_set.returncode, 0, f"set-android-device fallito: {res_set.stderr}")
            set_out = json.loads(res_set.stdout)
            self.assertTrue(set_out["success"])
            self.assertEqual(set_out["action"], "added")
            self.assertTrue(set_out["smartphone_android"]["is_samsung"])

            saved_obj = json.loads(prof_path.read_text(encoding="utf-8"))
            and_cfg = saved_obj["archivi_e_integrazioni"]["smartphone_android"]
            self.assertEqual(and_cfg["brand"], "samsung")
            self.assertEqual(and_cfg["model"], "SM-A256B")
            self.assertEqual(and_cfg["last_endpoint"], "10.166.217.192:5555")
            self.assertEqual(and_cfg["connection_mode"], "hotspot_tcpip")

            # Validazione JSON Schema Draft 7 (e rifiuto chiavi sconosciute)
            try:
                import jsonschema
                schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
                jsonschema.validate(instance=saved_obj, schema=schema)
                bad_obj = json.loads(json.dumps(saved_obj))
                bad_obj["archivi_e_integrazioni"]["smartphone_android"]["adb_path"] = "C:\\adb.exe"
                with self.assertRaises(jsonschema.ValidationError):
                    jsonschema.validate(instance=bad_obj, schema=schema)
            except ImportError:
                pass

            # Percentuale onboarding invariata
            res_st1 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "status", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            st1 = json.loads(res_st1.stdout)
            self.assertTrue(st1["domain_checks"]["smartphone_android"])
            self.assertEqual(st1["completion_percentage"], pct_before)

            res_st1_txt = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "status", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertIn("Smartphone Android", res_st1_txt.stdout)
            self.assertIn("SM-A256B", res_st1_txt.stdout)

            res_show1 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "show", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertIn("Smartphone Android", res_show1.stdout)
            self.assertIn("10.166.217.192:5555", res_show1.stdout)

            res_cd1 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "check-domain", "android", "--user-root", str(user_root)],
                capture_output=True, text=True, encoding="utf-8",
            )
            cd1 = json.loads(res_cd1.stdout)
            self.assertTrue(cd1["configured"])
            self.assertIn("usage_hint", cd1)
            self.assertEqual(cd1["smartphone_android"]["model"], "SM-A256B")

            # Rendering Markdown portabile (zero path assoluti Windows)
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("### 📱 Smartphone Android Collegato", md_text)
            self.assertIn("SM-A256B", md_text)
            self.assertIn("10.166.217.192:5555", md_text)
            self.assertIn("Blocco automatico", md_text)
            self.assertIsNone(re.search(r"(?<!file:///)(?<![A-Za-z0-9_])[A-Za-z]:[/\\]", md_text))

            # Preservazione in migrate-v2 e migrate-local-paths
            res_mv2 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "migrate-v2", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_mv2.returncode, 0)
            self.assertIn("smartphone_android", json.loads(prof_path.read_text(encoding="utf-8"))["archivi_e_integrazioni"])

            res_mlp = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "migrate-local-paths", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_mlp.returncode, 0)
            self.assertIn("smartphone_android", json.loads(prof_path.read_text(encoding="utf-8"))["archivi_e_integrazioni"])

            # 3. Rimozione idempotente con remove-android-device
            res_rm = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "remove-android-device", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_rm.returncode, 0)
            self.assertTrue(json.loads(res_rm.stdout)["removed"])
            self.assertNotIn("smartphone_android", json.loads(prof_path.read_text(encoding="utf-8"))["archivi_e_integrazioni"])
            self.assertNotIn("Smartphone Android Collegato", md_path.read_text(encoding="utf-8"))

            res_rm2 = subprocess.run(
                [sys.executable, str(MANAGER_SCRIPT), "remove-android-device", "--user-root", str(user_root), "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_rm2.returncode, 0)
            self.assertFalse(json.loads(res_rm2.stdout)["removed"])


def run_tests():
    """Esecutore test con exit code esplicito."""
    print("================================================================================")
    print(" 🧪 AVVIO TEST AUTOMATIZZATI: PROCEDURE/_SISTEMA/SYS-000-QUICKBOOT-AZIENDA (SYS-000)")
    print("================================================================================")
    suite = unittest.TestLoader().loadTestsFromTestCase(TestQuickbootAzienda)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if result.wasSuccessful():
        print("\n✅ TUTTI I TEST DI SYS-000 SONO STATI SUPERATI CON SUCCESSO!")
        return 0
    else:
        print(f"\n❌ FALLITI {len(result.failures)} TEST, ERRORI {len(result.errors)}")
        return 1


if __name__ == "__main__":
    sys.exit(run_tests())
