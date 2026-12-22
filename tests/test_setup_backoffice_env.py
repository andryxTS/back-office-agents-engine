#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit test per i subcomandi di provisioning in tools/setup_backoffice_env.py."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import setup_backoffice_env as sbe


class TestSetupBackofficeEnv(unittest.TestCase):
    def test_scaffold_user_repo_dry_run_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "back-office-utente-acme"

            # Dry-run non crea file su disco
            parser = sbe.build_parser()
            args_dry = parser.parse_args(
                ["scaffold-user-repo", "--slug", "acme", "--base-dir", str(base), "--git-init", "--dry-run", "--json"]
            )
            code, res = sbe.cmd_scaffold_user_repo(args_dry)
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertFalse(target.exists())
            self.assertIn(".backoffice-user.json", res["created_files"])

            # Creazione reale con --git-init
            args_real = parser.parse_args(
                ["scaffold-user-repo", "--slug", "acme", "--base-dir", str(base), "--git-init", "--json"]
            )
            code2, res2 = sbe.cmd_scaffold_user_repo(args_real)
            self.assertEqual(code2, 0)
            self.assertTrue(res2["ok"])
            self.assertTrue(res2["git_initialized"])
            self.assertTrue((target / ".git").exists())

            # Verifica contenuto JSON e assenza dati personali
            meta = json.loads((target / ".backoffice-user.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["profile"], "acme")
            self.assertEqual(meta["engine_repo"], "back-office-agents-suite")

            prof = json.loads((target / "config" / "profilo_azienda.json").read_text(encoding="utf-8"))
            self.assertEqual(prof["meta"]["profile_slug"], "acme")

            self.assertTrue((target / "archivi" / "manifest.json").is_file())
            self.assertTrue((target / "archivi" / "rubrica_contatti.json").is_file())

            agents_txt = (target / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("back-office-utente-acme", agents_txt)
            self.assertNotIn("sergon", agents_txt.lower())

            # Secondo run idempotente: tutti i file esistenti vengono skippati
            code3, res3 = sbe.cmd_scaffold_user_repo(args_real)
            self.assertEqual(code3, 0)
            self.assertEqual(res3["created_files"], [])
            self.assertGreater(len(res3["skipped_files"]), 10)

    def test_scaffold_user_repo_invalid_slug(self):
        parser = sbe.build_parser()
        args = parser.parse_args(["scaffold-user-repo", "--slug", "A", "--dry-run"])
        code, res = sbe.cmd_scaffold_user_repo(args)
        self.assertEqual(code, 1)
        self.assertFalse(res["ok"])

    def test_install_playwright_dry_run_and_already_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools_dir = Path(tmp) / "tools"
            parser = sbe.build_parser()

            # Dry-run quando non installato
            args_dry = parser.parse_args(["install-playwright", "--tools-dir", str(tools_dir), "--dry-run", "--json"])
            code, res = sbe.cmd_install_playwright(args_dry)
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertFalse(res["already_installed"])
            self.assertEqual(res["env"]["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"], "1")

            # Simula installazione gia' presente
            pkg = tools_dir / "node_modules" / "playwright" / "package.json"
            pkg.parent.mkdir(parents=True, exist_ok=True)
            pkg.write_text(json.dumps({"name": "playwright", "version": "1.50.0"}), encoding="utf-8")

            args_check = parser.parse_args(["install-playwright", "--tools-dir", str(tools_dir), "--json"])
            code2, res2 = sbe.cmd_install_playwright(args_check)
            self.assertEqual(code2, 0)
            self.assertTrue(res2["already_installed"])
            self.assertEqual(res2["version"], "1.50.0")

    def test_install_global_agents_create_uptodate_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "template.md"
            dst = tmp_path / ".gemini" / "config" / "AGENTS.md"
            src.write_text("# Global Rules v1\n", encoding="utf-8")

            parser = sbe.build_parser()

            # Dry-run creazione
            args_dry = parser.parse_args(
                ["install-global-agents", "--source", str(src), "--target", str(dst), "--dry-run"]
            )
            code, res = sbe.cmd_install_global_agents(args_dry)
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "would_create")
            self.assertFalse(dst.exists())

            # Creazione reale
            args_real = parser.parse_args(["install-global-agents", "--source", str(src), "--target", str(dst)])
            code2, res2 = sbe.cmd_install_global_agents(args_real)
            self.assertEqual(code2, 0)
            self.assertEqual(res2["status"], "created")
            self.assertEqual(dst.read_text(encoding="utf-8"), "# Global Rules v1\n")

            # Secondo run identico -> up_to_date
            code3, res3 = sbe.cmd_install_global_agents(args_real)
            self.assertEqual(code3, 0)
            self.assertEqual(res3["status"], "up_to_date")
            self.assertIsNone(res3["backup_path"])

            # Aggiornamento template -> crea backup e aggiorna
            src.write_text("# Global Rules v2\n", encoding="utf-8")
            code4, res4 = sbe.cmd_install_global_agents(args_real)
            self.assertEqual(code4, 0)
            self.assertEqual(res4["status"], "updated")
            self.assertIsNotNone(res4["backup_path"])
            self.assertTrue(Path(res4["backup_path"]).is_file())
            self.assertEqual(Path(res4["backup_path"]).read_text(encoding="utf-8"), "# Global Rules v1\n")
            self.assertEqual(dst.read_text(encoding="utf-8"), "# Global Rules v2\n")

    def test_ssh_config_quotes_identity_file_and_pip_prefer_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = tmp_path / "config"
            key_with_spaces = tmp_path / "Mario Rossi" / "my_key"
            sbe._upsert_ssh_config_block(cfg, "mario", key_with_spaces)
            sbe._upsert_engine_ssh_config_block(cfg, key_with_spaces)
            txt = cfg.read_text(encoding="utf-8")
            self.assertIn(f'IdentityFile "{key_with_spaces.resolve().as_posix()}"', txt)

            parser = sbe.build_parser()
            args_deps = parser.parse_args(["install-deps", "--dry-run", "--json"])
            code, res = sbe.cmd_install_deps(args_deps)
            self.assertEqual(code, 0)
            self.assertIn("--prefer-binary", res["pip_command"])

    def test_install_mcp_config_create_preserve_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / ".gemini" / "config" / "mcp_config.json"
            parser = sbe.build_parser()

            # Dry-run su file inesistente
            args_dry = parser.parse_args(["install-mcp-config", "--target", str(dst), "--dry-run", "--json"])
            code, res = sbe.cmd_install_mcp_config(args_dry)
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "would_create")
            self.assertFalse(dst.exists())

            # Pre-popola un altro MCP server per verificare preservazione
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(json.dumps({"mcpServers": {"custom-tool": {"command": "echo"}}}), encoding="utf-8")

            args_real = parser.parse_args(["install-mcp-config", "--target", str(dst), "--json"])
            code2, res2 = sbe.cmd_install_mcp_config(args_real)
            self.assertEqual(code2, 0)
            self.assertEqual(res2["status"], "updated")
            self.assertIsNotNone(res2["backup_path"])

            data = json.loads(dst.read_text(encoding="utf-8"))
            self.assertIn("custom-tool", data["mcpServers"])
            self.assertIn("chrome-devtools-mcp", data["mcpServers"])
            self.assertIn("--browserUrl=http://127.0.0.1:9223", data["mcpServers"]["chrome-devtools-mcp"]["args"])

            # Idempotente al secondo run
            code3, res3 = sbe.cmd_install_mcp_config(args_real)
            self.assertEqual(code3, 0)
            self.assertEqual(res3["status"], "up_to_date")
            self.assertIsNone(res3["backup_path"])

    def test_communication_style_scaffold_and_set_lifecycle(self):
        from tools import communication_style as cs

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "back-office-utente-studio"
            parser = sbe.build_parser()

            # 1. Default scaffold: nessun blocco iniettato in AGENTS.md
            args_def = parser.parse_args(
                ["scaffold-user-repo", "--slug", "studio", "--base-dir", str(base), "--json"]
            )
            code, res = sbe.cmd_scaffold_user_repo(args_def)
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            agents_txt = (target / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn(cs.STYLE_BEGIN_MARKER, agents_txt)
            info_def = cs.read_communication_style(target)
            self.assertEqual(info_def["register"], "default")
            self.assertEqual(info_def["title"], "")
            self.assertFalse(info_def["enabled"])
            self.assertFalse(info_def["block_present"])

            # 2. Dry-run set-communication-style: non modifica disco
            args_dry = parser.parse_args(
                [
                    "set-communication-style",
                    "--user-dir",
                    str(target),
                    "--register",
                    "lei",
                    "--title",
                    "Ingegnere",
                    "--dry-run",
                    "--json",
                ]
            )
            code_d, res_d = sbe.cmd_set_communication_style(args_dry)
            self.assertEqual(code_d, 0)
            self.assertTrue(res_d["dry_run"])
            self.assertTrue(res_d["changed"])
            self.assertNotIn(cs.STYLE_BEGIN_MARKER, (target / "AGENTS.md").read_text(encoding="utf-8"))

            # 3. Applica Lei + Ingegnere (aggiunge anche sezione finta notifiche e PROC-001 da preservare)
            agents_path = target / "AGENTS.md"
            agents_path.write_text(
                agents_txt + "\n| **`PROC-001`** | Demo | trigger | script | path |\n",
                encoding="utf-8",
            )
            args_lei = parser.parse_args(
                [
                    "set-communication-style",
                    "--user-dir",
                    str(target),
                    "--register",
                    "lei",
                    "--title",
                    "Ingegnere",
                    "--json",
                ]
            )
            code_l, res_l = sbe.cmd_set_communication_style(args_lei)
            self.assertEqual(code_l, 0)
            self.assertEqual(res_l["status"], "applied")
            self.assertTrue(res_l["changed"])
            updated = agents_path.read_text(encoding="utf-8")
            self.assertIn(cs.STYLE_BEGIN_MARKER, updated)
            self.assertIn("PROC-001", updated)
            self.assertLess(updated.index(cs.STYLE_BEGIN_MARKER), updated.index("## Profilo Aziendale"))
            self.assertEqual(
                res_l["preview"],
                "Buongiorno Ingegnere, sono a Sua disposizione, mi dica da dove dobbiamo partire.",
            )

            # Idempotenza
            code_l2, res_l2 = sbe.cmd_set_communication_style(args_lei)
            self.assertEqual(code_l2, 0)
            self.assertEqual(res_l2["status"], "unchanged")
            self.assertFalse(res_l2["changed"])

            # 4. Aggiorna titolo
            args_upd = parser.parse_args(
                [
                    "set-communication-style",
                    "--user-dir",
                    str(target),
                    "--register",
                    "lei",
                    "--title",
                    "Avvocato",
                    "--json",
                ]
            )
            code_u, res_u = sbe.cmd_set_communication_style(args_upd)
            self.assertEqual(code_u, 0)
            self.assertEqual(res_u["status"], "applied")
            info_u = cs.read_communication_style(target)
            self.assertEqual(info_u["register"], "lei")
            self.assertEqual(info_u["title"], "Avvocato")
            self.assertTrue(info_u["block_present"])

            # 5. Reset a default: rimuove completamente il blocco e preserva PROC-001
            args_rst = parser.parse_args(
                [
                    "set-communication-style",
                    "--user-dir",
                    str(target),
                    "--register",
                    "default",
                    "--title",
                    "",
                    "--json",
                ]
            )
            code_r, res_r = sbe.cmd_set_communication_style(args_rst)
            self.assertEqual(code_r, 0)
            self.assertEqual(res_r["status"], "removed")
            after_rst = agents_path.read_text(encoding="utf-8")
            self.assertNotIn(cs.STYLE_BEGIN_MARKER, after_rst)
            self.assertNotIn(cs.STYLE_END_MARKER, after_rst)
            self.assertIn("PROC-001", after_rst)
            self.assertIn("## Profilo Aziendale", after_rst)

            # 6. Scaffold diretto con Lei + Dottore
            target2 = base / "back-office-utente-studio2"
            args_s2 = parser.parse_args(
                [
                    "scaffold-user-repo",
                    "--slug",
                    "studio2",
                    "--base-dir",
                    str(base),
                    "--comm-register",
                    "lei",
                    "--comm-title",
                    "Dottore",
                    "--json",
                ]
            )
            code_s2, res_s2 = sbe.cmd_scaffold_user_repo(args_s2)
            self.assertEqual(code_s2, 0)
            self.assertTrue(res_s2["communication_style"]["enabled"])
            info_s2 = cs.read_communication_style(target2)
            self.assertEqual(info_s2["register"], "lei")
            self.assertEqual(info_s2["title"], "Dottore")
            self.assertTrue(info_s2["block_present"])


if __name__ == "__main__":
    unittest.main()
