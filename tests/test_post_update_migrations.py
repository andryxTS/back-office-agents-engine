#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari (stdlib unittest) per tools/post_update_migrations.py."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import post_update_migrations as pum


REAL_ENGINE_ROOT = Path(__file__).resolve().parent.parent


def _setup_fake_engine(tmp_path: Path, template_text: str, known_hashes: dict | None = None) -> Path:
    eng = tmp_path / "engine"
    (eng / "config" / "migrations").mkdir(parents=True)
    (eng / "config" / "global_agents.template.md").write_text(template_text, encoding="utf-8")
    if known_hashes is not None:
        (eng / "config" / "global_agents_known_hashes.json").write_text(
            json.dumps(known_hashes, indent=2),
            encoding="utf-8",
        )
    return eng


class TestPostUpdateMigrations(unittest.TestCase):
    def test_normalize_and_v1_hash_match_cross_user(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            real_known = pum.load_known_hashes(REAL_ENGINE_ROOT)
            real_tpl = (REAL_ENGINE_ROOT / "config" / "global_agents.template.md").read_text(encoding="utf-8")
            self.assertTrue(real_known["known_template_hashes"])

            proc = subprocess.run(
                ["git", "-C", str(REAL_ENGINE_ROOT), "show", "d2b3545f75d3d390c9190e5ef5f54a9e1c4f0339:config/global_agents.template.md"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            v1_mario_crlf = (
                proc.stdout
                .replace("C:\\Users\\info", "C:\\Users\\mario")
                .replace("C:/Users/info", "C:/Users/mario")
                .replace("\n", "\r\n")
            )

            eng = _setup_fake_engine(
                tmp_path,
                real_tpl,
                json.loads((REAL_ENGINE_ROOT / "config" / "global_agents_known_hashes.json").read_text(encoding="utf-8")),
            )
            user = tmp_path / "user"
            user.mkdir()
            target = tmp_path / "home" / "AGENTS.md"
            target.parent.mkdir(parents=True)
            target.write_text(v1_mario_crlf, encoding="utf-8", newline="")

            res = pum.sync_global_agents(eng, user, target_path=target, allow_maintainer=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "updated_deterministic")
            self.assertIsNotNone(res["backup_path"])
            self.assertTrue(Path(res["backup_path"]).is_file())
            updated = target.read_text(encoding="utf-8")
            self.assertIn("<!-- BEGIN BACKOFFICE-MANAGED -->", updated)
            self.assertNotIn("Regista", updated)
            state = json.loads((user / "runtime" / "global_agents_sync_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["last_mode"], "updated_deterministic")

    def test_managed_block_update_preserves_user_custom_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            old_managed = "<!-- BEGIN BACKOFFICE-MANAGED -->\n# REGOLE v1\n" + ("Riga standard.\n" * 40) + "<!-- END BACKOFFICE-MANAGED -->"
            new_managed = "<!-- BEGIN BACKOFFICE-MANAGED -->\n# REGOLE v2\n" + ("Riga aggiornata.\n" * 40) + "<!-- END BACKOFFICE-MANAGED -->"
            custom_tail = "\n\n## Mie Regole Personali\n- Rispondi sempre in modo telegrafico.\n"

            known = {
                "schema_version": "1.0",
                "known_template_hashes": [],
                "known_managed_hashes": [{"sha256": pum.sha256_normalized(old_managed)}],
                "deprecated_global_skills": [],
            }
            eng = _setup_fake_engine(tmp_path, new_managed, known)
            user = tmp_path / "user"
            user.mkdir()
            target = tmp_path / "AGENTS.md"
            target.write_text(old_managed + custom_tail, encoding="utf-8")

            res = pum.sync_global_agents(eng, user, target_path=target, allow_maintainer=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "updated_managed_block")
            merged = target.read_text(encoding="utf-8")
            self.assertIn("# REGOLE v2", merged)
            self.assertNotIn("# REGOLE v1", merged)
            self.assertIn("Rispondi sempre in modo telegrafico.", merged)

    def test_custom_file_triggers_needs_agent_merge_and_staging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            new_tpl = "<!-- BEGIN BACKOFFICE-MANAGED -->\n# REGOLE v2\n" + ("Regola standard suite.\n" * 40) + "<!-- END BACKOFFICE-MANAGED -->\n"
            custom_cur = "# Mio file personalizzato\n" + ("Regola custom importante.\n" * 40)

            eng = _setup_fake_engine(
                tmp_path,
                new_tpl,
                {"schema_version": "1.0", "known_template_hashes": [], "known_managed_hashes": [], "deprecated_global_skills": []},
            )
            user = tmp_path / "user"
            user.mkdir()
            target = tmp_path / "AGENTS.md"
            target.write_text(custom_cur, encoding="utf-8")

            res = pum.sync_global_agents(eng, user, target_path=target, allow_maintainer=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "needs_agent_merge")
            staged = Path(res["staged_file"])
            self.assertTrue(staged.is_file())
            self.assertTrue(Path(res["current_file"]).is_file())
            self.assertTrue(Path(res["template_file"]).is_file())

            merged = new_tpl + "\n## Regole Personali Utente\n- Regola custom importante.\n"
            staged.write_text(merged, encoding="utf-8")
            app = pum.apply_staged_global_agents(eng, user, staged, target_path=target)
            self.assertTrue(app["ok"])
            self.assertEqual(app["status"], "applied_agent_merge")
            self.assertFalse(staged.parent.exists())
            self.assertIn("Regola custom importante.", target.read_text(encoding="utf-8"))
            self.assertIn("<!-- BEGIN BACKOFFICE-MANAGED -->", target.read_text(encoding="utf-8"))

    def test_apply_staged_rejects_invalid_or_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            tpl = "<!-- BEGIN BACKOFFICE-MANAGED -->\n" + ("A" * 1000) + "\n<!-- END BACKOFFICE-MANAGED -->"
            eng = _setup_fake_engine(tmp_path, tpl, {"schema_version": "1.0"})
            user = tmp_path / "user"
            user.mkdir()
            target = tmp_path / "AGENTS.md"
            target.write_text(tpl + ("B" * 3000), encoding="utf-8")

            too_small = tmp_path / "small.md"
            too_small.write_text("<!-- BEGIN BACKOFFICE-MANAGED -->\ncorto\n<!-- END BACKOFFICE-MANAGED -->", encoding="utf-8")
            self.assertFalse(pum.apply_staged_global_agents(eng, user, too_small, target_path=target)["ok"])

            no_markers = tmp_path / "nomarkers.md"
            no_markers.write_text("X" * 2000, encoding="utf-8")
            self.assertFalse(pum.apply_staged_global_agents(eng, user, no_markers, target_path=target)["ok"])

            too_big = tmp_path / "big.md"
            too_big.write_text("<!-- BEGIN BACKOFFICE-MANAGED -->\n" + ("Z" * 25000) + "\n<!-- END BACKOFFICE-MANAGED -->", encoding="utf-8")
            self.assertFalse(pum.apply_staged_global_agents(eng, user, too_big, target_path=target)["ok"])

            suspicious = tmp_path / "trunc.md"
            suspicious.write_text("<!-- BEGIN BACKOFFICE-MANAGED -->\n" + ("Y" * 700) + "\n<!-- END BACKOFFICE-MANAGED -->", encoding="utf-8")
            self.assertFalse(pum.apply_staged_global_agents(eng, user, suspicious, target_path=target)["ok"])

    def test_maintainer_guard_skips_auto_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            eng = _setup_fake_engine(tmp_path, "<!-- BEGIN BACKOFFICE-MANAGED -->\n# X\n<!-- END BACKOFFICE-MANAGED -->")
            (eng / ".no-auto-update").write_text("", encoding="utf-8")
            user = tmp_path / "user"
            user.mkdir()
            res = pum.run_migrations(engine_root=eng, user_root=user, target_path=tmp_path / "AGENTS.md", allow_maintainer=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "skipped_maintainer")

    def test_archive_deprecated_global_skills_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            eng = _setup_fake_engine(
                tmp_path,
                "tpl",
                {"schema_version": "1.0", "deprecated_global_skills": ["multi-agent-orchestration"]},
            )
            skills_dir = tmp_path / "skills"
            archive_dir = tmp_path / "_archived_skills"
            old_skill = skills_dir / "multi-agent-orchestration"
            old_skill.mkdir(parents=True)
            (old_skill / "SKILL.md").write_text("old", encoding="utf-8")

            r1 = pum.archive_deprecated_global_skills(eng, skills_dir=skills_dir, archive_dir=archive_dir)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["archived"], ["multi-agent-orchestration"])
            self.assertFalse(old_skill.exists())
            self.assertTrue((archive_dir / "multi-agent-orchestration" / "SKILL.md").is_file())

            r2 = pum.archive_deprecated_global_skills(eng, skills_dir=skills_dir, archive_dir=archive_dir)
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["archived"], [])
            self.assertEqual(r2["already_absent"], ["multi-agent-orchestration"])

    def test_retry_cap_prevents_infinite_agent_wakeup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            tpl = "<!-- BEGIN BACKOFFICE-MANAGED -->\n" + ("T" * 800) + "\n<!-- END BACKOFFICE-MANAGED -->"
            eng = _setup_fake_engine(tmp_path, tpl, {"schema_version": "1.0", "known_template_hashes": [], "known_managed_hashes": []})
            user = tmp_path / "user"
            (user / "runtime").mkdir(parents=True)
            target = tmp_path / "AGENTS.md"
            target.write_text("# Custom\n" + ("C" * 800), encoding="utf-8")

            tpl_sha = pum.sha256_normalized(tpl)
            (user / "runtime" / "global_agents_sync_state.json").write_text(
                json.dumps({"attempts": 2, "attempts_for_template": tpl_sha}),
                encoding="utf-8",
            )

            res = pum.sync_global_agents(eng, user, target_path=target, allow_maintainer=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "skipped_max_attempts")


if __name__ == "__main__":
    unittest.main()
