#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_procedura.py - Suite unitaria per la procedura di riferimento Blueprint Standard v2.0.
Verifica conformità al blueprint_manifest.json, output CLI/JSON e risoluzione dinamica
ENGINE_ROOT (sia in-repo/fallback ./utente/ sia in architettura Dual-Repo Fratelli).
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
SCRIPT = DIR / "esegui_esempio.py"
MANIFEST = DIR.parent / "blueprint_manifest.json"


def _load_esempio_module():
    spec = importlib.util.spec_from_file_location("esegui_esempio", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestBlueprintEsempio(unittest.TestCase):
    """Verifica conformità del modello esempio al blueprint_manifest.json."""

    def test_required_blueprint_structure(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for fname in manifest["required_files"]:
            self.assertTrue((DIR / fname).is_file(), f"Mancante {fname}")
        for dname in manifest["required_dirs"]:
            self.assertTrue((DIR / dname).is_dir(), f"Mancante dir {dname}")
        proc_md = (DIR / "PROCEDURA.md").read_text(encoding="utf-8")
        badge = manifest["procedura_md_rules"]["required_header_badge"]
        self.assertIn(badge, proc_md)
        self.assertLessEqual(
            len(proc_md.encode("utf-8")),
            manifest["procedura_md_rules"]["max_size_bytes"],
        )

    def test_cli_text_and_sections(self):
        res = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("SEZIONE 1:", res.stdout)
        self.assertIn("SEZIONE 2:", res.stdout)

    def test_cli_json_output(self):
        res = subprocess.run([sys.executable, str(SCRIPT), "--json", "--dry-run"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["blueprint_version"], "2.0")
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["totale_voci"], 2)
        self.assertEqual(data["alert_rilevati"], 1)
        self.assertIn("workspace", data)

    def test_resolve_engine_root_dual_repo_and_env(self):
        mod = _load_esempio_module()
        tmp = Path(tempfile.mkdtemp(prefix="test_dual_repo_bp_"))
        try:
            engine_dir = tmp / "back-office-agents-suite"
            (engine_dir / "tools").mkdir(parents=True, exist_ok=True)
            (engine_dir / "tools" / "workspace_paths.py").write_text("# stub\n", encoding="utf-8")

            user_proc_dir = tmp / "back-office-utente-demo" / "procedure" / "PROC-999-demo"
            user_proc_dir.mkdir(parents=True, exist_ok=True)
            fake_script = user_proc_dir / "esegui_demo.py"
            fake_script.write_text("# stub\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("BACKOFFICE_ENGINE_DIR", None)
                self.assertEqual(mod.resolve_engine_root(fake_script), engine_dir.resolve())

            env_engine = tmp / "custom-engine"
            (env_engine / "tools").mkdir(parents=True, exist_ok=True)
            (env_engine / "tools" / "workspace_paths.py").write_text("# stub\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"BACKOFFICE_ENGINE_DIR": str(env_engine)}):
                self.assertEqual(mod.resolve_engine_root(fake_script), env_engine.resolve())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
