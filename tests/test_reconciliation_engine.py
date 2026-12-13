#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Suite di test end-to-end per tools/reconciliation, Demo_Sandbox_Riconciliazione e ScadenziarioSensor."""

from __future__ import annotations

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
DEMO_DIR = ENGINE_ROOT / "Demo_Sandbox_Riconciliazione"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR), str(DEMO_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import fatturapa_engine  # noqa: E402
import reset_demo  # noqa: E402
import sepa_validators  # noqa: E402
import backoffice_watcher  # noqa: E402
from tools.reconciliation.adapters.loader import apply_status_update, load_dataset_from_config  # noqa: E402
from tools.reconciliation.matcher import load_rules, reconcile_dataset  # noqa: E402
from tools.reconciliation.outputs import generate_outputs  # noqa: E402


class TestReconciliationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.ref_date = datetime.date(2026, 11, 30)
        self.meta = reset_demo.reset_demo(
            base_dir=self.tmp_dir,
            ref_date=self.ref_date,
            skip_gsheet=True,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_demo_assets_iban_and_p7m(self) -> None:
        self.assertTrue(Path(self.meta["excel_file"]).is_file())
        xml_dir = Path(self.meta["fatturapa_dir"])
        p7m_files = list(xml_dir.glob("*.xml.p7m"))
        self.assertEqual(len(p7m_files), 1)
        insp = fatturapa_engine.inspect_invoice(str(p7m_files[0]))
        self.assertTrue(insp["success"])
        self.assertTrue(insp["is_p7m"])
        self.assertEqual(insp["documento"]["numero"], "FP-2026/303")
        self.assertAlmostEqual(insp["documento"]["importo_totale_documento"], 1650.00, places=2)

        # Verifica tutti gli IBAN anagrafica + company
        cfg = json.loads(Path(self.meta["sources_excel"]).read_text(encoding="utf-8"))
        self.assertTrue(sepa_validators.validate_iban(cfg["company"]["iban"])["valid"])
        anag = json.loads((self.tmp_dir / "Condivisi" / "anagrafiche.json").read_text(encoding="utf-8"))
        for cp in anag["counterparties"]:
            if cp.get("iban"):
                self.assertTrue(
                    sepa_validators.validate_iban(cp["iban"])["valid"],
                    f"IBAN non valido per {cp['name']}: {cp['iban']}",
                )

    def test_02_profile_1_excel_all_7_triggers_and_sepa(self) -> None:
        ds = load_dataset_from_config(Path(self.meta["sources_excel"]))
        rules = load_rules(self.tmp_dir / "rules.json")
        rep = reconcile_dataset(ds, rules=rules, reference_date=self.ref_date)

        trigger_ids = {t.trigger_id for t in rep.triggers}
        expected_ids = {f"TRIG-REC-0{i}" for i in range(1, 8)}
        self.assertEqual(trigger_ids, expected_ids)

        # Verifiche numeriche al centesimo
        self.assertEqual(rep.stats["unbilled_orders_total"], 3904.0)
        self.assertEqual(rep.stats["sepa_approved_count"], 2)
        self.assertEqual(rep.stats["sepa_approved_total"], 2200.0)
        self.assertEqual(rep.stats["sepa_blocked_count"], 1)
        self.assertEqual(rep.stats["sepa_blocked_total"], 1650.0)

        # Residuo Officine Friuli = 2800.00
        friuli = next(r for r in rep.active_invoices if r.invoice.doc_id == "FT-2026/099")
        self.assertEqual(float(friuli.paid_amount), 1200.0)
        self.assertEqual(float(friuli.residual_amount), 2800.0)

        # Bonifico cumulativo Gruppo Beta = 1850.00
        self.assertEqual(len(rep.cumulative_proposals), 1)
        self.assertEqual(rep.cumulative_proposals[0]["total_matched"], 1850.0)

        # Output Safe Drafts + SEPA pain.001 valido
        out_dir = self.tmp_dir / "out_p1"
        outputs = generate_outputs(rep, ds, out_dir=out_dir, sync_todo=False)
        self.assertIsNotNone(outputs["sepa"])
        sepa_insp = sepa_validators.inspect_sepa_pain001(outputs["sepa"]["file"])
        quad = sepa_insp.get("quadratura") or {}
        self.assertTrue(quad.get("all_checks_passed"))
        self.assertEqual(quad.get("calculated_nb_of_txs"), 2)
        self.assertAlmostEqual(float(quad.get("calculated_ctrl_sum")), 2200.00, places=2)

        # Verifica header X-Unsent: 1 sulle bozze .eml
        self.assertGreaterEqual(len(outputs["drafts"]), 3)
        for d in outputs["drafts"]:
            raw_eml = Path(d["file"]).read_text(encoding="utf-8", errors="replace")
            self.assertIn("X-Unsent: 1", raw_eml)

    def test_03_parity_excel_vs_fatturapa_profile_2(self) -> None:
        rules = load_rules(self.tmp_dir / "rules.json")
        ds1 = load_dataset_from_config(Path(self.meta["sources_excel"]))
        ds2 = load_dataset_from_config(Path(self.meta["sources_cloud"]))
        rep1 = reconcile_dataset(ds1, rules=rules, reference_date=self.ref_date)
        rep2 = reconcile_dataset(ds2, rules=rules, reference_date=self.ref_date)

        self.assertEqual(rep1.stats["trigger_ids"], rep2.stats["trigger_ids"])
        self.assertEqual(rep1.stats["unbilled_orders_total"], rep2.stats["unbilled_orders_total"])
        self.assertEqual(rep1.stats["sepa_approved_total"], rep2.stats["sepa_approved_total"])
        self.assertEqual(rep1.stats["sepa_blocked_total"], rep2.stats["sepa_blocked_total"])
        self.assertEqual(
            float(rep1.cashflow["15gg"].net_cashflow),
            float(rep2.cashflow["15gg"].net_cashflow),
        )

    def test_04_live_writeback_removes_falso_insoluto(self) -> None:
        sources_p1 = Path(self.meta["sources_excel"])
        res = apply_status_update(sources_p1, doc_id="FT-2026/108", new_status="Pagata", notify_3016=False)
        self.assertTrue(res["ok"])
        self.assertTrue(Path(res["backup"]).is_file())

        ds = load_dataset_from_config(sources_p1)
        rules = load_rules(self.tmp_dir / "rules.json")
        rep = reconcile_dataset(ds, rules=rules, reference_date=self.ref_date)
        self.assertNotIn("TRIG-REC-01", rep.stats["trigger_ids"])

    def test_05_watcher_scadenziario_sensor_integration(self) -> None:
        state_db = self.tmp_dir / "watcher_test.sqlite"
        out = backoffice_watcher.poll_once(
            user_root=self.tmp_dir,
            state_db=state_db,
            dry_run=True,
            no_notify=True,
            scadenziario_sources=Path(self.meta["sources_excel"]),
            scadenziario_rules=self.tmp_dir / "rules.json",
            scadenziario_force=True,
        )
        self.assertIn("scadenziario", out["sensors"])
        self.assertEqual(out["sensors"]["scadenziario"]["signals_emitted"], 1)
        self.assertEqual(out["matched_or_notified"], 1)
        self.assertEqual(out["results"][0]["rule_id"], "scadenziario_anomalie")
        self.assertEqual(out["results"][0]["decision"], "match")


if __name__ == "__main__":
    unittest.main()
