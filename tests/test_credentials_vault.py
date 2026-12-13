#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_credentials_vault.py
-------------------------------
Test suite isolata (TemporaryDirectory) per il workflow Git-native di
`tools/credentials_manager.py`: `set`, `remove`, `status`, `unlock` e `sync-down` locale-first.

Zero chiamate a Google Drive reale e isolamento completo da cache/vault reali dell'utente.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from tools import credentials_manager as cm


class TestCredentialsVaultGitNative(unittest.TestCase):
    """Verifica cifratura atomica, status read-only, unlock offline e sync-down locale-first."""

    def setUp(self) -> None:
        self._tmpdir_obj = tempfile.TemporaryDirectory(prefix="bo_vault_test_")
        self.tmp_root = Path(self._tmpdir_obj.name)
        self.user_root = self.tmp_root / "user_repo"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        self.cache_file = self.tmp_root / "os_cache" / "secrets_cache.json"
        self.mirror_cache = self.tmp_root / "mirror_cache" / "secrets_cache.json"
        self.fake_appdata = self.tmp_root / "appdata"
        self.fake_appdata.mkdir(parents=True, exist_ok=True)

        self.test_passphrase = "TestPassphrase!Vault#2026-Isolated"
        self.wrong_passphrase = "WrongPassphrase!Invalid#9999"
        self.secret_val_1 = "SuperSecretApiToken_Alpha_98765"
        self.secret_val_2 = "SecondSecretValue_Beta_54321"
        self.email_pwd = "TopSecretImapPwd_Gamma_11223"

        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "BACKOFFICE_USER_DIR": str(self.user_root),
                "BACKOFFICE_SECRETS_CACHE_FILE": str(self.cache_file),
                "BACKOFFICE_SECRETS_KEY": self.test_passphrase,
                "APPDATA": str(self.fake_appdata),
            },
            clear=False,
        )
        self._env_patch.start()

        self._mirror_patch = mock.patch.object(
            cm, "get_gemini_mirror_cache_path", return_value=self.mirror_cache
        )
        self._mirror_patch.start()

        self._official_dir_patch = mock.patch.object(
            cm, "get_official_config_dir", return_value=self.fake_appdata / "backoffice"
        )
        self._official_dir_patch.start()

    def tearDown(self) -> None:
        self._official_dir_patch.stop()
        self._mirror_patch.stop()
        self._env_patch.stop()
        self._tmpdir_obj.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc = cm.main(argv)
        return rc, stdout_buf.getvalue(), stderr_buf.getvalue()

    def _assert_no_secrets_leaked(self, text: str) -> None:
        for sensitive in (
            self.test_passphrase,
            self.wrong_passphrase,
            self.secret_val_1,
            self.secret_val_2,
            self.email_pwd,
        ):
            self.assertNotIn(sensitive, text, "Valore sensibile esposto inattesamente nell'output!")

    # ------------------------------------------------------------------
    # 1. set: scrittura atomica, header PBKDF2/600000, .bak, sync cache, git_hint
    # ------------------------------------------------------------------
    def test_01_set_atomic_bak_auto_cache_sync_and_git_hint(self) -> None:
        vault_path = self.user_root / "config" / "secrets.enc"
        bak_path = self.user_root / "config" / "secrets.enc.bak"

        # Prima scrittura con --sync-cache per inizializzare la cache locale
        rc1, out1, err1 = self._run_cli([
            "set",
            "--section", "env",
            "--name", "TEST_API_KEY",
            "--value", self.secret_val_1,
            "--sync-cache",
            "--json",
        ])
        self.assertEqual(rc1, 0, f"set #1 fallito: {err1}")
        self._assert_no_secrets_leaked(out1 + err1)

        data1 = json.loads(out1)
        self.assertTrue(data1["ok"])
        self.assertEqual(data1["action"], "set")
        self.assertTrue(data1["cache_synced"])
        self.assertEqual(data1["env_keys_count"], 1)
        self.assertEqual(data1["email_accounts_count"], 0)
        self.assertIn("config/secrets.enc", data1["git_hint"])
        self.assertIn("git commit", data1["git_hint"])

        self.assertTrue(vault_path.is_file())
        self.assertFalse(bak_path.is_file(), "Il .bak non deve esistere prima della seconda modifica")
        self.assertTrue(self.cache_file.is_file())

        # Verifica header pubblico PBKDF2-SHA256 + 600000 iterazioni
        envelope1 = json.loads(vault_path.read_text(encoding="utf-8"))
        self.assertEqual(envelope1["format"], "backoffice-secrets-v1")
        self.assertEqual(envelope1["kdf"], "pbkdf2-sha256")
        self.assertEqual(envelope1["iterations"], 600000)
        self._assert_no_secrets_leaked(vault_path.read_text(encoding="utf-8"))

        # Seconda modifica SENZA --sync-cache: crea .bak e aggiorna automaticamente la cache esistente
        rc2, out2, err2 = self._run_cli([
            "set",
            "--section", "env",
            "--name", "SECOND_TOKEN",
            "--value", self.secret_val_2,
            "--json",
        ])
        self.assertEqual(rc2, 0, f"set #2 fallito: {err2}")
        self._assert_no_secrets_leaked(out2 + err2)

        data2 = json.loads(out2)
        self.assertTrue(data2["ok"])
        self.assertTrue(data2["cache_synced"], "La cache esistente deve aggiornarsi automaticamente")
        self.assertEqual(data2["env_keys_count"], 2)
        self.assertEqual(data2["git_hint"], cm.GIT_VAULT_HINT)

        # Verifica presenza .bak valido e cache allineata
        self.assertTrue(bak_path.is_file(), "La seconda scrittura deve generare secrets.enc.bak")
        bak_payload = cm.load_vault(bak_path, self.test_passphrase)
        self.assertIn("TEST_API_KEY", bak_payload["env"])
        self.assertNotIn("SECOND_TOKEN", bak_payload["env"])

        self.assertEqual(cm.get_secret("TEST_API_KEY"), self.secret_val_1)
        self.assertEqual(cm.get_secret("SECOND_TOKEN"), self.secret_val_2)

        # Verifica --no-sync-cache per opt-out esplicito + sezione email_accounts con --json '<obj>' --output-json
        acc_json = json.dumps({"email": "test@example.it", "password": self.email_pwd})
        rc3, out3, err3 = self._run_cli([
            "set",
            "--section", "email_accounts",
            "--name", "pec_test",
            "--json", acc_json,
            "--output-json",
            "--no-sync-cache",
        ])
        self.assertEqual(rc3, 0, f"set #3 fallito: {err3}")
        self._assert_no_secrets_leaked(out3 + err3)
        data3 = json.loads(out3)
        self.assertTrue(data3["ok"])
        self.assertFalse(data3["cache_synced"])
        self.assertEqual(data3["email_accounts_count"], 1)

        # La cache non è stata aggiornata grazie a --no-sync-cache
        cache_now = json.loads(self.cache_file.read_text(encoding="utf-8"))
        self.assertNotIn("pec_test", cache_now.get("email_accounts", {}))

    # ------------------------------------------------------------------
    # 2. status --json: campi richiesti e zero leak
    # ------------------------------------------------------------------
    def test_02_status_json_fields_and_zero_secret_leak(self) -> None:
        vault_path = self.user_root / "config" / "secrets.enc"

        # Prima della creazione del vault, senza chiave configurata
        with mock.patch.dict(os.environ, {"BACKOFFICE_SECRETS_KEY": ""}, clear=False):
            rc0, out0, err0 = self._run_cli(["status", "--json"])
            self.assertEqual(rc0, 0, err0)
            st0 = json.loads(out0)
            self.assertTrue(st0["ok"])
            self.assertFalse(st0["vault_exists"])
            self.assertIsNone(st0["vault_size_bytes"])
            self.assertIsNone(st0["vault_sha256_prefix"])
            self.assertFalse(st0["key_configured"])
            self.assertEqual(st0["key_source"], "none")
            self.assertFalse(st0["cache_exists"])
            self.assertFalse(st0["cache_in_sync"])
            self.assertTrue(st0["tracked_by_git_recommended"])
            self.assertIsNone(st0["keys_count"])

        # Popola vault + cache
        rc_s1, _, _ = self._run_cli([
            "set", "--section", "env", "--name", "API_A", "--value", self.secret_val_1, "--sync-cache", "--json"
        ])
        self.assertEqual(rc_s1, 0)
        rc_s2, _, _ = self._run_cli([
            "set", "--section", "email_accounts", "--name", "info",
            "--json", json.dumps({"email": "info@example.it", "password": self.email_pwd}),
            "--output-json",
        ])
        self.assertEqual(rc_s2, 0)

        rc, out, err = self._run_cli(["status", "--json"])
        self.assertEqual(rc, 0, err)
        self._assert_no_secrets_leaked(out + err)

        st = json.loads(out)
        expected_sha = hashlib.sha256(vault_path.read_bytes()).hexdigest()[:12]

        self.assertTrue(st["ok"])
        self.assertEqual(Path(st["vault_path"]).resolve(), vault_path.resolve())
        self.assertTrue(st["vault_exists"])
        self.assertGreater(st["vault_size_bytes"], 0)
        self.assertEqual(st["vault_sha256_prefix"], expected_sha)
        self.assertIn(st["cipher"], ("aes-256-gcm", "hmac-sha256-ctr-fallback"))
        self.assertEqual(st["iterations"], 600000)
        self.assertTrue(st["key_configured"])
        self.assertEqual(st["key_source"], "env")
        self.assertEqual(Path(st["cache_path"]).resolve(), self.cache_file.resolve())
        self.assertTrue(st["cache_exists"])
        self.assertTrue(st["cache_in_sync"])
        self.assertTrue(st["tracked_by_git_recommended"])
        self.assertEqual(st["keys_count"], {"env": 1, "email_accounts": 1, "total": 2})

        # Verifica anche che i nomi/valori dei segreti non siano nell'output JSON di status
        self.assertNotIn("API_A", out)
        self.assertNotIn("info@example.it", out)

    # ------------------------------------------------------------------
    # 3. unlock --json: 0 chiamate Drive, cache ricreata e cache_in_sync True
    # ------------------------------------------------------------------
    def test_03_unlock_offline_zero_drive_calls(self) -> None:
        rc_set, _, _ = self._run_cli([
            "set", "--section", "env", "--name", "UNLOCK_KEY", "--value", self.secret_val_1, "--sync-cache", "--json"
        ])
        self.assertEqual(rc_set, 0)
        self.assertTrue(self.cache_file.is_file())

        # Elimina cache temporanea
        self.cache_file.unlink()
        self.assertFalse(self.cache_file.is_file())

        # Blocca rete e gdrive CLI per dimostrare 0 chiamate Drive
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("urlopen non deve essere chiamato!")), \
             mock.patch("shutil.which", side_effect=AssertionError("shutil.which non deve essere chiamato!")):
            rc_u, out_u, err_u = self._run_cli(["unlock", "--json"])

        self.assertEqual(rc_u, 0, f"unlock fallito: {err_u}")
        self._assert_no_secrets_leaked(out_u + err_u)

        res = json.loads(out_u)
        self.assertTrue(res["ok"])
        self.assertEqual(res["source"], "local_vault")
        self.assertEqual(res["env_keys_count"], 1)
        self.assertEqual(res["email_accounts_count"], 0)
        self.assertTrue(self.cache_file.is_file())
        self.assertEqual(cm.get_secret("UNLOCK_KEY"), self.secret_val_1)

        # Verifica status -> cache_in_sync == True
        rc_st, out_st, _ = self._run_cli(["status", "--json"])
        self.assertEqual(rc_st, 0)
        st = json.loads(out_st)
        self.assertTrue(st["cache_exists"])
        self.assertTrue(st["cache_in_sync"])

    # ------------------------------------------------------------------
    # 4. sync-down locale-first (0 chiamate Drive) e --from-drive legacy mockato
    # ------------------------------------------------------------------
    def test_04_sync_down_local_first_and_from_drive_routing(self) -> None:
        rc_set, _, _ = self._run_cli([
            "set", "--section", "env", "--name", "LOCAL_KEY", "--value", self.secret_val_1, "--json"
        ])
        self.assertEqual(rc_set, 0)
        if self.cache_file.is_file():
            self.cache_file.unlink()

        # Locale-first: secrets.enc presente -> 0 chiamate Drive
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("urlopen vietato in locale-first!")), \
             mock.patch("shutil.which", side_effect=AssertionError("shutil.which vietato in locale-first!")):
            rc_sd, out_sd, err_sd = self._run_cli(["sync-down", "--json"])

        self.assertEqual(rc_sd, 0, f"sync-down locale-first fallito: {err_sd}")
        self._assert_no_secrets_leaked(out_sd + err_sd)
        sd_data = json.loads(out_sd)
        self.assertTrue(sd_data["ok"])
        self.assertEqual(sd_data["source"], "local_repo_vault")
        self.assertEqual(sd_data["env_keys_count"], 1)
        self.assertEqual(cm.get_secret("LOCAL_KEY"), self.secret_val_1)

        # Verifica anche alias `pull` in modalità locale-first
        self.cache_file.unlink()
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("urlopen vietato in pull locale-first!")), \
             mock.patch("shutil.which", side_effect=AssertionError("shutil.which vietato in pull locale-first!")):
            rc_pull, out_pull, err_pull = self._run_cli(["pull", "--json"])
        self.assertEqual(rc_pull, 0, err_pull)
        self.assertEqual(json.loads(out_pull)["source"], "local_repo_vault")

        # --from-drive deve instradare esplicitamente sul ramo Google Drive (mockato)
        drive_vault_path = self.tmp_root / "mock_drive_secrets.enc"
        cm.save_vault(
            drive_vault_path,
            {"version": 1, "env": {"FROM_DRIVE_ONLY": self.secret_val_2}, "email_accounts": {}},
            self.test_passphrase,
        )

        def _fake_drive_cli_download(_bin: str, _folder: str, _fname: str, dest: Path) -> tuple[bool, str]:
            shutil.copy2(drive_vault_path, dest)
            return True, "Mock download OK"

        with mock.patch("shutil.which", return_value="/mock/bin/gdrive") as mock_which, \
             mock.patch.object(cm, "_sync_down_gdrive_cli", side_effect=_fake_drive_cli_download) as mock_dl:
            rc_fd, out_fd, err_fd = self._run_cli(["sync-down", "--from-drive", "--json"])

        self.assertEqual(rc_fd, 0, f"sync-down --from-drive fallito: {err_fd}")
        self._assert_no_secrets_leaked(out_fd + err_fd)
        mock_which.assert_called_once_with("gdrive")
        mock_dl.assert_called_once()

        fd_data = json.loads(out_fd)
        self.assertTrue(fd_data["ok"])
        self.assertEqual(fd_data["source"], "google_drive")
        self.assertEqual(cm.get_secret("FROM_DRIVE_ONLY"), self.secret_val_2)

    # ------------------------------------------------------------------
    # 5. remove: rimozione chiave + aggiornamento cache + keys_count decrementato
    # ------------------------------------------------------------------
    def test_05_remove_updates_cache_and_decrements_keys_count(self) -> None:
        self._run_cli([
            "set", "--section", "env", "--name", "KEEP_ME", "--value", self.secret_val_1, "--sync-cache", "--json"
        ])
        self._run_cli([
            "set", "--section", "env", "--name", "DROP_ME", "--value", self.secret_val_2, "--json"
        ])

        rc_before, out_before, _ = self._run_cli(["status", "--json"])
        self.assertEqual(rc_before, 0)
        self.assertEqual(json.loads(out_before)["keys_count"], {"env": 2, "email_accounts": 0, "total": 2})

        rc_rm, out_rm, err_rm = self._run_cli([
            "remove", "--section", "env", "--name", "DROP_ME", "--json"
        ])
        self.assertEqual(rc_rm, 0, f"remove fallito: {err_rm}")
        self._assert_no_secrets_leaked(out_rm + err_rm)

        rm_data = json.loads(out_rm)
        self.assertTrue(rm_data["ok"])
        self.assertEqual(rm_data["action"], "remove")
        self.assertTrue(rm_data["cache_synced"])
        self.assertEqual(rm_data["env_keys_count"], 1)
        self.assertEqual(rm_data["git_hint"], cm.GIT_VAULT_HINT)

        self.assertEqual(cm.get_secret("KEEP_ME"), self.secret_val_1)
        self.assertIsNone(cm.get_secret("DROP_ME"))

        rc_after, out_after, _ = self._run_cli(["status", "--json"])
        self.assertEqual(rc_after, 0)
        st_after = json.loads(out_after)
        self.assertTrue(st_after["cache_in_sync"])
        self.assertEqual(st_after["keys_count"], {"env": 1, "email_accounts": 0, "total": 1})

    # ------------------------------------------------------------------
    # 6. Chiave errata: unlock exit 1 senza leak, status non crasha
    # ------------------------------------------------------------------
    def test_06_wrong_key_unlock_fails_cleanly_and_status_does_not_crash(self) -> None:
        rc_set, _, _ = self._run_cli([
            "set", "--section", "env", "--name", "LOCKED_KEY", "--value", self.secret_val_1, "--sync-cache", "--json"
        ])
        self.assertEqual(rc_set, 0)

        # unlock con chiave errata -> exit 1, errore pulito, nessun leak
        rc_u, out_u, err_u = self._run_cli([
            "unlock", "--key", self.wrong_passphrase, "--json"
        ])
        self.assertEqual(rc_u, 1)
        self._assert_no_secrets_leaked(out_u + err_u)
        err_payload = json.loads(out_u)
        self.assertFalse(err_payload["ok"])
        self.assertIn("error", err_payload)
        self.assertTrue(err_payload["error"])

        # status con chiave errata -> exit 0, nessun crash, keys_count None, cache_in_sync False
        rc_st, out_st, err_st = self._run_cli([
            "status", "--key", self.wrong_passphrase, "--json"
        ])
        self.assertEqual(rc_st, 0, err_st)
        self._assert_no_secrets_leaked(out_st + err_st)
        st = json.loads(out_st)
        self.assertTrue(st["ok"])
        self.assertTrue(st["vault_exists"])
        self.assertTrue(st["key_configured"])
        self.assertEqual(st["key_source"], "cli")
        self.assertIsNone(st["keys_count"])
        self.assertFalse(st["cache_in_sync"])

        # unlock su vault inesistente -> exit 1, errore pulito
        missing_vault = self.tmp_root / "non_existent.enc"
        rc_m, out_m, err_m = self._run_cli(["unlock", "--in", str(missing_vault), "--json"])
        self.assertEqual(rc_m, 1)
        self._assert_no_secrets_leaked(out_m + err_m)
        self.assertFalse(json.loads(out_m)["ok"])

    # ------------------------------------------------------------------
    # 7. Cache sbloccata senza chiave in memoria (scenario Setup Script remoto)
    # ------------------------------------------------------------------
    def test_07_status_cache_ready_without_key(self) -> None:
        rc_set, _, err_set = self._run_cli([
            "set", "--section", "env", "--name", "TELEGRAM_BOT_TOKEN", "--value", self.secret_val_1, "--sync-cache", "--json"
        ])
        self.assertEqual(rc_set, 0, err_set)
        self.assertTrue(self.cache_file.is_file())

        # Simula sessione chat remota dove la passphrase non è in env/disco, ma la cache sì
        with mock.patch.dict(os.environ, {"BACKOFFICE_SECRETS_KEY": ""}, clear=False):
            rc_json, out_json, err_json = self._run_cli(["status", "--json"])
            self.assertEqual(rc_json, 0, err_json)
            self._assert_no_secrets_leaked(out_json + err_json)
            st = json.loads(out_json)
            self.assertTrue(st["ok"])
            self.assertTrue(st["cache_exists"])
            self.assertTrue(st["cache_ready"])
            self.assertEqual(st["cache_keys_count"], {"env": 1, "email_accounts": 0, "total": 1})
            self.assertFalse(st["key_configured"])
            self.assertIsNone(st["keys_count"])

            rc_txt, out_txt, err_txt = self._run_cli(["status"])
            self.assertEqual(rc_txt, 0, err_txt)
            self._assert_no_secrets_leaked(out_txt + err_txt)
            self.assertIn("State: UNLOCKED", out_txt)
            self.assertIn("ready=True", out_txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
