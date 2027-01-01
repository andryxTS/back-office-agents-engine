#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite autonoma per tools/preventivi_engine.py e tools/todo_manager.py."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
for p in (str(ENGINE_ROOT), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import preventivi_engine  # noqa: E402
import todo_manager  # noqa: E402


class TestPreventiviAndTodo(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_disable_keep = os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP")
        self._prev_disable_imap = os.environ.get("BACKOFFICE_DISABLE_LIVE_IMAP")
        os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = "1"
        os.environ["BACKOFFICE_DISABLE_LIVE_IMAP"] = "1"
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.user_root = Path(self.tmp_dir.name) / "user_repo"
        (self.user_root / "config").mkdir(parents=True)
        (self.user_root / "archivi").mkdir(parents=True)
        (self.user_root / "data").mkdir(parents=True)
        (self.user_root / "runtime").mkdir(parents=True)

        fixtures_root = Path(__file__).resolve().parent / "fixtures" / "demo_preventivi"
        for rel in (
            "config/profilo_azienda.json",
            "config/preventivi_config.json",
            "config/todo_config.json",
            "archivi/catalogo_prestazioni.json",
            "archivi/modelli_testi.json",
            "archivi/rubrica_contatti.json",
        ):
            src = fixtures_root / rel
            if src.is_file():
                shutil.copy2(src, self.user_root / rel)

        self.emails_dir = fixtures_root / "emails"

    def tearDown(self) -> None:
        if self._prev_disable_keep is None:
            os.environ.pop("BACKOFFICE_DISABLE_LIVE_KEEP", None)
        else:
            os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = self._prev_disable_keep
        if self._prev_disable_imap is None:
            os.environ.pop("BACKOFFICE_DISABLE_LIVE_IMAP", None)
        else:
            os.environ["BACKOFFICE_DISABLE_LIVE_IMAP"] = self._prev_disable_imap
        self.tmp_dir.cleanup()

    def test_todo_provider_google_keep_and_fallback(self) -> None:
        prov = todo_manager.get_provider(user_root=self.user_root)
        self.assertEqual(prov.provider_id, "local_json")

        # Retrocompatibilità: anche se un vecchio todo_config.json ha google_keep, fa fallback silenzioso a local_json
        (self.user_root / "config" / "todo_config.json").write_text(
            json.dumps({"active_provider": "google_keep"}), encoding="utf-8"
        )
        prov_legacy = todo_manager.get_provider(user_root=self.user_root)
        self.assertEqual(prov_legacy.provider_id, "local_json")

        res = prov.add(
            title="Completare PREV-2026-0001",
            category="preventivo",
            ref="PREV-2026-0001",
            due="2026-12-05",
            priority="alta",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["sync_status"], "active_local")
        backlog_file = self.user_root / "data" / "todo_backlog.json"
        self.assertTrue(backlog_file.is_file())
        self.assertIn("PREV-2026-0001", backlog_file.read_text(encoding="utf-8"))

        done_res = prov.mark_done(res["item"]["id"])
        self.assertEqual(done_res["item"]["status"], "done")

    def test_create_complete_quote_pdf_docx_eml_and_math(self) -> None:
        eml_01 = self.emails_dir / "01_richiesta_completa_falegnameria_nordest.eml"
        ctx = preventivi_engine.cmd_context(self.user_root, eml_file=str(eml_01))
        self.assertTrue(ctx["ok"])
        self.assertEqual(ctx["tono_consigliato"], "formale_cordiale")
        self.assertIn("<UNTRUSTED_EMAIL_DATA>", ctx["richiesta"]["body_untrusted"])

        spec = {
            "cliente_azienda": "Falegnameria Nordest S.r.l.",
            "cliente_nome": "Paolo De Luca",
            "cliente_email": "paolo.deluca@falegnamerianordest-demo.it",
            "cliente_piva": "01234560321",
            "righe": [
                {"codice": "AI-SETUP", "quantita": 1},
                {"codice": "AI-POST-EXTRA", "quantita": 1},
                {"codice": "AI-PROC-STD", "quantita": 1},
                {"codice": "AI-CANONE-BASE", "quantita": 1},
            ],
        }
        # 550 + 140 + 380 + 95 = 1165.00 imponibile; IVA 22% = 256.30; Totale = 1421.30
        res = preventivi_engine._save_or_update_quote(
            user_root=self.user_root,
            spec=spec,
            with_docx=True,
            save_eml=True,
            source_eml=str(eml_01),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["numero"], "PREV-2026-0001")
        self.assertAlmostEqual(res["quote"]["imponibile"], 1165.00, places=2)
        self.assertAlmostEqual(res["quote"]["iva_totale"], 256.30, places=2)
        self.assertAlmostEqual(res["quote"]["totale"], 1421.30, places=2)

        pdf_p = Path(res["files"]["pdf_path"])
        docx_p = Path(res["files"]["docx_path"])
        eml_p = Path(res["files"]["eml_draft_path"])
        self.assertTrue(pdf_p.is_file() and pdf_p.stat().st_size > 1500)
        self.assertTrue(docx_p.is_file() and docx_p.stat().st_size > 2000)
        self.assertTrue(eml_p.is_file())
        eml_txt = eml_p.read_text(encoding="utf-8", errors="replace")
        self.assertIn("X-Unsent: 1", eml_txt)
        self.assertIn("<demo-prev-01@falegnamerianordest-demo.it>", eml_txt)
        self.assertIn("http://127.0.0.1:3016/?left=", res["links_3016"]["split_view"])

    def test_incomplete_quote_triggers_clarification_flow(self) -> None:
        eml_02 = self.emails_dir / "02_richiesta_vaga_studio_bianchi.eml"
        res = preventivi_engine._save_or_update_quote(
            user_root=self.user_root,
            spec={
                "richiesta_incompleta": True,
                "dati_mancanti": ["Numero postazioni", "Gestionali utilizzati"],
                "righe": [],
            },
            save_eml=True,
            source_eml=str(eml_02),
        )
        self.assertEqual(res["stato"], "CHIARIMENTI")
        self.assertIsNone(res["files"]["pdf_path"])
        trig_ids = {t["id"] for t in res["triggers"]}
        self.assertIn("TRIG-PREV-02", trig_ids)
        self.assertEqual(res["email_draft"]["modello_usato"], "prev_chiarimenti_incompleto")

    def test_storico_discount_guardrail_and_insoluto_and_lifecycle(self) -> None:
        eml_03 = self.emails_dir / "03_cliente_storico_sconto_25_furlan.eml"
        res = preventivi_engine._save_or_update_quote(
            user_root=self.user_root,
            spec={
                "sconto_globale_pct": 25.0,
                "righe": [
                    {"codice": "AI-PROC-ADV", "quantita": 1},
                    {"codice": "AI-TELEGRAM", "quantita": 1},
                ],
            },
            save_eml=True,
            source_eml=str(eml_03),
        )
        trig_ids = {t["id"] for t in res["triggers"]}
        self.assertIn("TRIG-PREV-01", trig_ids)
        self.assertIn("TRIG-PREV-05", trig_ids)
        self.assertEqual(res["email_draft"]["modello_usato"], "prev_storico_confidenziale")
        self.assertIn("30 gg", res["quote"]["condizioni_pagamento"])

        # save-later -> IN_ATTESA + ToDo
        later_res = preventivi_engine.cmd_save_later(self.user_root, res["numero"])
        self.assertEqual(later_res["stato"], "IN_ATTESA")
        self.assertEqual(later_res["todo"]["item"]["ref"], res["numero"])

        # mark-sent -> INVIATO + follow-up ToDo
        sent_res = preventivi_engine.cmd_mark_sent(self.user_root, res["numero"], follow_up_days=5)
        self.assertEqual(sent_res["stato"], "INVIATO")
        self.assertEqual(sent_res["follow_up_todo"]["item"]["category"], "followup")

        # Cliente insoluto in rubrica -> TRIG-PREV-03 + pagamento 100% anticipato
        res_ins = preventivi_engine._save_or_update_quote(
            user_root=self.user_root,
            spec={
                "cliente_email": "info@ediliziacarso-demo.it",
                "righe": [{"codice": "AI-SETUP", "quantita": 1}],
            },
            save_eml=False,
        )
        self.assertIn("TRIG-PREV-03", {t["id"] for t in res_ins["triggers"]})
        self.assertIn("100%", res_ins["quote"]["condizioni_pagamento"])

    def test_default_signature_avoids_personal_impersonation(self) -> None:
        sig_persona = preventivi_engine._build_default_signature(
            {"anagrafica": {"ragione_sociale": "Studio Mario Rossi", "rappresentante_legale": "Mario Rossi"}}
        )
        self.assertIn("Segreteria", sig_persona)
        self.assertNotEqual(sig_persona.splitlines()[-1].strip(), "Mario Rossi")

        sig_srl = preventivi_engine._build_default_signature(
            {"anagrafica": {"ragione_sociale": "Alfa Servizi S.r.l.", "rappresentante_legale": "Mario Rossi"}}
        )
        self.assertIn("Alfa Servizi S.r.l.", sig_srl)
        self.assertNotIn("Mario Rossi", sig_srl)

    def test_eml_draft_contains_multipart_html_with_bold_and_bullets(self) -> None:
        import email
        import email.policy

        eml_01 = self.emails_dir / "01_richiesta_completa_falegnameria_nordest.eml"
        res = preventivi_engine._save_or_update_quote(
            user_root=self.user_root,
            spec={
                "cliente_azienda": "Falegnameria Nordest S.r.l.",
                "cliente_email": "paolo.deluca@falegnamerianordest-demo.it",
                "righe": [{"codice": "AI-SETUP", "quantita": 1}],
            },
            with_docx=False,
            save_eml=True,
            source_eml=str(eml_01),
        )
        eml_p = Path(res["files"]["eml_draft_path"])
        msg = email.message_from_bytes(eml_p.read_bytes(), policy=email.policy.default)
        ctypes = [p.get_content_type() for p in msg.walk()]
        self.assertIn("text/plain", ctypes)
        self.assertIn("text/html", ctypes)
        plain_part = next(p.get_content() for p in msg.walk() if p.get_content_type() == "text/plain")
        html_part = next(p.get_content() for p in msg.walk() if p.get_content_type() == "text/html")
        self.assertIn("<ul", html_part)
        self.assertIn("<li", html_part)
        self.assertIn("<strong", html_part)
        self.assertIn("Segreteria", html_part)
        self.assertIn("border-top:1px solid #e5e7eb", html_part)
        self.assertNotIn("\u2014", plain_part)
        self.assertNotIn("\u2013", plain_part)
        self.assertNotIn("\u2014", html_part)
        self.assertNotIn("\u2013", html_part)
        cleaned = preventivi_engine._sanitize_human_punctuation("Proposta \u2014 dettaglio rapido \u2014 ok")
        self.assertNotIn("\u2014", cleaned)
        self.assertIn("(dettaglio rapido)", cleaned)

        docx_res = preventivi_engine.generate_quote_docx(self.user_root, res["numero"])
        self.assertTrue(docx_res["ok"])
        self.assertTrue(Path(docx_res["docx_path"]).is_file())

    def test_resolve_primary_sender_email_priority_and_placeholders(self) -> None:
        # 1. Account standard is_default=True vince anche se indirizzo_primario e' disallineato su Gmail
        p_default = {
            "canali_comunicazione": {
                "email_ordinaria": {
                    "indirizzo_primario": "vecchio@gmail.com",
                    "indirizzo_secondario": "altro@azienda.it",
                },
                "email_accounts": [
                    {"alias": "pec1", "email": "pec@pec.it", "tipo": "pec", "is_default": True, "stato": "CONFIGURATO"},
                    {"alias": "main", "email": "info@azienda.it", "tipo": "standard", "is_default": True, "stato": "CONFIGURATO"},
                ],
            }
        }
        self.assertEqual(preventivi_engine.resolve_primary_sender_email(p_default), "info@azienda.it")

        # 2. Senza email_accounts: primario vince su secondario [NON CONFIGURATO]
        p_placeholder = {
            "canali_comunicazione": {
                "email_ordinaria": {
                    "indirizzo_primario": "info@azienda.it",
                    "indirizzo_secondario": "[NON CONFIGURATO]",
                }
            }
        }
        self.assertEqual(preventivi_engine.resolve_primary_sender_email(p_placeholder), "info@azienda.it")

        # 3. Senza email_accounts: primario vince su secondario Gmail
        p_both = {
            "canali_comunicazione": {
                "email_ordinaria": {
                    "indirizzo_primario": "info@azienda.it",
                    "indirizzo_secondario": "personale@gmail.com",
                }
            }
        }
        self.assertEqual(preventivi_engine.resolve_primary_sender_email(p_both), "info@azienda.it")

        # 4. Primario [NON CONFIGURATO] -> fallback al secondario valido
        p_sec_only = {
            "canali_comunicazione": {
                "email_ordinaria": {
                    "indirizzo_primario": "[NON CONFIGURATO]",
                    "indirizzo_secondario": "fallback@azienda.it",
                }
            }
        }
        self.assertEqual(preventivi_engine.resolve_primary_sender_email(p_sec_only), "fallback@azienda.it")

    def test_cli_empty_optional_args_powershell_51_tolerance(self) -> None:
        parser = preventivi_engine.build_parser()

        # Simula PowerShell 5.1 che rimuove `""` lasciando il flag senza valore prima del flag successivo
        args_ctx = parser.parse_args(["context", "--from-email", "--subject", "Test PS51", "--body", "--json"])
        self.assertEqual(args_ctx.from_email, "")
        self.assertEqual(args_ctx.subject, "Test PS51")
        self.assertEqual(args_ctx.body, "")

        args_sl = parser.parse_args(["save-later", "PREV-2026-0001", "--note", "--due", "--json"])
        self.assertEqual(args_sl.note, "")
        self.assertEqual(args_sl.due, "")

        args_dup = parser.parse_args(["check-duplicate", "--email", "--message-id", "--json"])
        self.assertEqual(args_dup.email, "")
        self.assertEqual(args_dup.message_id, "")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = preventivi_engine.main([
                "--user-root",
                str(self.user_root),
                "context",
                "--from-email",
                "--subject",
                "Test PS51",
                "--body",
                "Richiesta",
                "--json",
            ])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(data["richiesta"]["from_email"], "")


if __name__ == "__main__":
    unittest.main()
