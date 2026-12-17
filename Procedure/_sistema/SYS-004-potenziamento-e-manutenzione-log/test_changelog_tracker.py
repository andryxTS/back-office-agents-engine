#!/usr/bin/env python3
"""Unit test offline per changelog_tracker.py e integrazione SYS-004."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = SCRIPT_DIR.parents[2]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

import changelog_tracker as ct  # noqa: E402
import optimizer_engine as oe  # noqa: E402


SAMPLE_RELEASES = {
    "contentHash": "sha256:test123",
    "latest": {
        "hub": {"version": "2.41.2", "date": "2026-12-15", "highlights": ["Fix sign-out"]},
    },
    "releases": [
        {"product": "hub", "version": "2.41.2", "date": "2026-12-15", "description": "Fix sign-outs", "url": "/docs/changelog/?tab=hub#rel-hub-2.41.2"},
        {"product": "hub", "version": "2.41.1", "date": "2026-12-15", "description": "MCP Apps & browser", "url": "/docs/changelog/?tab=hub#rel-hub-2.41.1"},
        {"product": "hub", "version": "2.40.1", "date": "2026-12-14", "description": "Disk writes", "url": "/docs/changelog/?tab=hub#rel-hub-2.40.1"},
        {"product": "hub", "version": "2.40.0", "date": "2026-12-11", "description": "Tab mute", "url": "/docs/changelog/?tab=hub#rel-hub-2.40.0"},
        {"product": "hub", "version": "2.39.0", "date": "2026-12-08", "description": "Forking", "url": "/docs/changelog/?tab=hub#rel-hub-2.39.0"},
        {"product": "hub", "version": "2.38.0", "date": "2026-12-03", "description": "Older release", "url": "/docs/changelog/?tab=hub#rel-hub-2.38.0"},
        {"product": "models", "version": "gemini-4-neon", "date": "2026-11-18", "description": "Gemini 4 Neon", "summary": "Flagship model.", "url": "/docs/changelog/?tab=hub#rel-models-gemini-4-neon"},
        {"product": "eclipse", "version": "1.2.1", "date": "2026-12-10", "description": "Ignored product", "url": "/docs/changelog/?tab=extensions"},
    ],
}

SAMPLE_MD = """# Changelog

## Antigravity App

### [v2.41.2](/releases?tab=hub&version=2.41.2 "View release 2.41.2")

December 15, 2026

**Fixes:**
* Fixed unexpected sign-outs.

---

### [v2.41.1](/releases?tab=hub&version=2.41.1 "View release 2.41.1")

December 15, 2026

**Improvements:**
* Added Reveal button.

---

### [v2.40.1](/releases?tab=hub&version=2.40.1 "View release 2.40.1")

December 14, 2026

* Reduced disk writes.

---

## Antigravity CLI

### [v1.5.30](/releases?tab=cli&version=1.5.30 "View release 1.5.30")
* CLI fix.
"""


class TestChangelogTracker(unittest.TestCase):
    def test_bootstrap_and_markdown_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "changelog.sqlite"
            res = ct.probe_changelog(
                ENGINE_ROOT,
                db_path=db,
                force=True,
                initial_analyze_count=3,
                releases_data=SAMPLE_RELEASES,
                changelog_md=SAMPLE_MD,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["pending_count"], 3)
            vers = [r["version"] for r in res["pending_releases"]]
            self.assertEqual(vers, ["2.41.2", "2.41.1", "2.40.1"])

            exp = ct.export_pending(ENGINE_ROOT, db_path=db)
            self.assertEqual(exp["pending_count"], 3)
            md_411 = next(r["markdown"] for r in exp["releases"] if r["version"] == "2.41.1")
            self.assertIn("Added Reveal button", md_411)
            self.assertNotIn("Reduced disk writes", md_411)

            # Fallback per models
            model_md = ct.extract_release_markdown(
                SAMPLE_MD,
                "models",
                "gemini-4-neon",
                release_obj=SAMPLE_RELEASES["releases"][6],
            )
            self.assertIn("Gemini 4 Neon", model_md)
            self.assertIn("Flagship model.", model_md)

    def test_every_two_cycles_gating_and_incremental_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "changelog.sqlite"
            # Bootstrap iniziale + marca tutto analyzed_no_action
            ct.probe_changelog(
                ENGINE_ROOT,
                db_path=db,
                force=True,
                initial_analyze_count=2,
                releases_data=SAMPLE_RELEASES,
                changelog_md=SAMPLE_MD,
            )
            ct.mark_analyzed(
                ENGINE_ROOT,
                db_path=db,
                items=[("hub", "2.41.2"), ("hub", "2.41.1")],
                status="analyzed_no_action",
                summary="Nessun impatto concreto",
            )

            # Ciclo 1 -> waiting_cycle (0 HTTP, due=False)
            r1 = ct.probe_changelog(
                ENGINE_ROOT,
                db_path=db,
                increment_cycle=True,
                releases_data=None,  # se facesse HTTP fallirebbe o toccherebbe rete
            )
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["due"])
            self.assertEqual(r1["reason"], "waiting_cycle")
            self.assertEqual(r1["cycle_counter"], 1)

            # Ciclo 2 -> due=True, rileva una nuova release 2.42.0
            updated_releases = json.loads(json.dumps(SAMPLE_RELEASES))
            updated_releases["releases"].insert(
                0,
                {
                    "product": "hub",
                    "version": "2.42.0",
                    "date": "2026-12-20",
                    "description": "New feature",
                    "url": "/docs/changelog/?tab=hub#rel-hub-2.42.0",
                },
            )
            r2 = ct.probe_changelog(
                ENGINE_ROOT,
                db_path=db,
                increment_cycle=True,
                releases_data=updated_releases,
                changelog_md=SAMPLE_MD,
            )
            self.assertTrue(r2["ok"])
            self.assertTrue(r2["due"])
            self.assertEqual(r2["pending_count"], 1)
            self.assertEqual(r2["pending_releases"][0]["version"], "2.42.0")

    def test_create_proposal_guardrail_and_yellow_lane_integration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_engine = Path(td) / "engine"
            fake_user = Path(td) / "user"
            (fake_engine / "tools").mkdir(parents=True)
            (fake_engine / "Manutentore" / "engine_proposals_inbox").mkdir(parents=True)
            real_file = fake_engine / "tools" / "sample_tool.py"
            real_file.write_text("print('ok')\n", encoding="utf-8")
            db = fake_engine / "Manutentore" / "antigravity_changelog.sqlite"

            ct.probe_changelog(
                fake_engine,
                db_path=db,
                force=True,
                initial_analyze_count=1,
                releases_data=SAMPLE_RELEASES,
                changelog_md=SAMPLE_MD,
            )

            # Guardrail: file inesistente -> rifiutato
            bad = ct.create_changelog_proposal(
                fake_engine,
                fake_user,
                db_path=db,
                product="hub",
                version="2.41.2",
                category="game_changer",
                title="Proposta vaga",
                problem="Problema",
                fix="Fix",
                reason="Motivo",
                target_files=["tools/non_esiste.py"],
                notify=False,
            )
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error"], "target_files_not_found")

            # File reale -> crea bundle AGY-CHANGELOG-* + manifest + PROPOSAL.md + riga DB
            good = ct.create_changelog_proposal(
                fake_engine,
                fake_user,
                db_path=db,
                product="hub",
                version="2.41.2",
                category="game_changer",
                title="Miglioria concreta sample_tool",
                problem="Limite attuale in sample_tool.py",
                fix="Usa la nuova API di v2.41.2",
                reason="Cambio architetturale su tool core",
                target_files=["tools/sample_tool.py"],
                notify=False,
            )
            self.assertTrue(good["ok"])
            bid = good["bundle_id"]
            pid = good["proposal_id"]
            self.assertTrue(bid.startswith("AGY-CHANGELOG-"))
            self.assertEqual(pid, "PROP-01")

            # analyze_inbox_bundles deve saltare AGY-CHANGELOG-*
            ab = oe.analyze_inbox_bundles(fake_engine / "Manutentore" / "engine_proposals_inbox", fake_engine)
            self.assertEqual(ab["bundles_analyzed"], 0)

            # resolve_proposal_review_context deve riconoscerla come approvabile
            ctx = oe.resolve_proposal_review_context(
                engine_root=fake_engine,
                bundle_id=bid,
                proposal_id=pid,
                title="[Antigravity 2.41.2 — Game Changer] Miglioria concreta sample_tool",
                summary="Limite attuale in sample_tool.py",
                kind="yellow_proposal",
            )
            self.assertTrue(ctx["can_approve"])
            self.assertEqual(ctx["bundle_id"], bid)
            self.assertEqual(ctx["proposal_id"], pid)
            self.assertTrue(Path(ctx["proposal_md_path"]).is_file())

            # Decisione reject sincronizzata su manifest + SQLite
            dec = oe.record_proposal_decision_in_manifest(
                engine_root=fake_engine,
                bundle_id=bid,
                proposal_id=pid,
                status="rejected",
                note="Non prioritario",
            )
            self.assertTrue(dec["ok"])
            st = ct.get_status(fake_engine, db_path=db)
            self.assertEqual(st["proposals"][0]["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
