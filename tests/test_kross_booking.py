#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_kross_booking.py
---------------------------
Suite di test E2E e unitari 100% isolati in directory temporanea per Kross Booking
(provider `mock`, `api_v5` con HTTP mockato, `cdp_fallback` CSV, hook Watcher e zero scritture Engine).
"""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import workspace_paths  # noqa: E402
from tools.kross_booking.providers import ApiV5ReadOnlyProvider, CdpFallbackProvider  # noqa: E402
from tools.watcher import backoffice_watcher  # noqa: E402


class _FakeHttpResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._data = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class TestKrossBookingE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user_repo"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "data").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        self.secrets_cache = Path(self._tmp.name) / "secrets_cache.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["BACKOFFICE_USER_DIR"] = str(self.user_root)
        env["BACKOFFICE_SECRETS_CACHE_FILE"] = str(self.secrets_cache)
        cmd = [sys.executable, str(ENGINE_ROOT / "tools" / "kross_booking_tool.py"), *args]
        return subprocess.run(
            cmd,
            cwd=str(ENGINE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_full_cli_workflow_mock_and_zero_engine_writes(self) -> None:
        # 1. Auth setup in modalità mock + verifica isolamento
        r_setup = self._run_cli("auth-setup", "--provider", "mock", "--watcher-sync-minutes", "30", "--enable", "--json")
        self.assertEqual(r_setup.returncode, 0, r_setup.stderr)
        setup_data = json.loads(r_setup.stdout)
        self.assertTrue(setup_data["ok"])
        self.assertTrue((self.user_root / "config" / "kross_booking.json").is_file())

        # 2. Sync full + sync incremental (idempotenza)
        r_sync1 = self._run_cli("sync", "--provider", "mock", "--mode", "full", "--json")
        self.assertEqual(r_sync1.returncode, 0, r_sync1.stderr)
        sync1 = json.loads(r_sync1.stdout)
        self.assertTrue(sync1["ok"])
        self.assertEqual(sync1["counts"]["properties"], 3)
        self.assertEqual(sync1["counts"]["reservations"], 6)
        self.assertTrue(Path(sync1["database"]).resolve().is_relative_to(self.user_root.resolve()))

        r_sync2 = self._run_cli("sync", "--provider", "mock", "--mode", "incremental", "--json")
        self.assertEqual(r_sync2.returncode, 0, r_sync2.stderr)

        # 3. Status
        r_st = self._run_cli("status", "--json")
        self.assertEqual(r_st.returncode, 0, r_st.stderr)
        st = json.loads(r_st.stdout)
        self.assertTrue(st["enabled"])
        self.assertEqual(st["database"]["counts"]["properties"], 3)
        self.assertEqual(st["database"]["counts"]["reservations"], 6)

        # 4. Arrivals & Departures (JSON + Markdown, assenza raw_json)
        r_arr = self._run_cli("arrivals", "--date", "today", "--days", "2", "--json")
        self.assertEqual(r_arr.returncode, 0, r_arr.stderr)
        arr = json.loads(r_arr.stdout)
        self.assertGreaterEqual(arr["count"], 2)
        self.assertNotIn("raw_json", r_arr.stdout)

        r_dep = self._run_cli("departures", "--date", "today", "--days", "1")
        self.assertEqual(r_dep.returncode, 0, r_dep.stderr)
        self.assertIn("Claire Moreau", r_dep.stdout)

        # 5. Reservations & Property Summary
        r_res = self._run_cli("reservations", "--channel", "Airbnb", "--json")
        self.assertEqual(r_res.returncode, 0, r_res.stderr)
        self.assertGreaterEqual(json.loads(r_res.stdout)["count"], 2)

        r_sum = self._run_cli("property-summary", "--json")
        self.assertEqual(r_sum.returncode, 0, r_sum.stderr)
        summary = json.loads(r_sum.stdout)
        self.assertEqual(summary["count"], 3)

        # 6. Charges unpaid-only & FTS5 search
        r_ch = self._run_cli("charges", "--unpaid-only", "--json")
        self.assertEqual(r_ch.returncode, 0, r_ch.stderr)
        self.assertGreaterEqual(json.loads(r_ch.stdout)["count"], 2)

        r_sr = self._run_cli("search", "--query", "Weber", "--json")
        self.assertEqual(r_sr.returncode, 0, r_sr.stderr)
        sr = json.loads(r_sr.stdout)
        self.assertEqual(sr["count"], 1)
        self.assertEqual(sr["items"][0]["guest_name"], "Lukas Weber")

        # 7. Export views (xlsx/csv e sqlite)
        r_ex1 = self._run_cli("export-view", "--type", "property-summary", "--format", "xlsx", "--json")
        self.assertEqual(r_ex1.returncode, 0, r_ex1.stderr)
        ex1 = json.loads(r_ex1.stdout)
        self.assertTrue(Path(ex1["file"]).is_file())
        self.assertTrue(Path(ex1["file"]).resolve().is_relative_to(self.user_root.resolve()))
        self.assertIn("sidecar://backoffice-suite/docx_preview/?file=", ex1["link"])

        r_ex2 = self._run_cli("export-view", "--format", "sqlite", "--json")
        self.assertEqual(r_ex2.returncode, 0, r_ex2.stderr)
        self.assertIn("kross_booking.sqlite", json.loads(r_ex2.stdout)["link"])

    def test_api_v5_readonly_guard_and_auth_flows(self) -> None:
        prov = ApiV5ReadOnlyProvider(hotel_id="H123", username="mario", password="secret")

        # Blocco assoluto su endpoint di scrittura/cancellazione
        for forbidden in ("/app/save-reservation", "/app/cancel-reservation", "/app/delete-charge", "/app/check-in"):
            with self.assertRaises(PermissionError):
                prov._post_read(forbidden, {})

        # Login OK
        with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse({"auth_token": "tok_abc"})):
            res = prov.authenticate()
            self.assertTrue(res["ok"])
            self.assertEqual(prov.auth_token, "tok_abc")

        # Challenge 2FA
        prov2 = ApiV5ReadOnlyProvider(hotel_id="H123", username="mario", password="secret")
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_FakeHttpResponse({"id_otp": "OTP-99", "otp_channels": ["email", "whatsapp"]}),
        ):
            res2 = prov2.authenticate()
            self.assertFalse(res2["ok"])
            self.assertTrue(res2["needs_2fa"])
            self.assertEqual(res2["id_otp"], "OTP-99")

        # Auto-refresh su HTTP 401
        refreshed_tokens = []
        prov3 = ApiV5ReadOnlyProvider(
            hotel_id="H123",
            username="mario",
            password="secret",
            auth_token="expired_tok",
            on_token_refresh=lambda t: refreshed_tokens.append(t),
        )
        http_401 = urllib.error.HTTPError("https://apiapp.krossbooking.com/v5/properties/get-list", 401, "Unauthorized", {}, io.BytesIO(b"{}"))
        side_effects = [
            http_401,
            _FakeHttpResponse({"auth_token": "fresh_tok"}),
            _FakeHttpResponse({"data": {"properties": [{"id_property": 1, "name": "Test"}]}}),
        ]
        with mock.patch("urllib.request.urlopen", side_effect=side_effects):
            out = prov3._post_read("/properties/get-list", {})
            self.assertEqual(out["data"]["properties"][0]["id_property"], 1)
            self.assertEqual(refreshed_tokens, ["fresh_tok"])

    def test_cdp_fallback_csv_parser(self) -> None:
        exp_dir = self.user_root / "runtime" / "kross_exports"
        exp_dir.mkdir(parents=True, exist_ok=True)
        csv_file = exp_dir / "prenotazioni_test.csv"
        csv_file.write_text(
            "id_reservation;struttura;proprietario;codice;canale;stato;arrivo;partenza;notti;ospite;totale;incassato\n"
            "7001;Villa Mare;Rossi;KR-7001;Booking.com;CONF;2026-12-10;2026-12-13;3;Anna Verdi;450,00;450,00\n",
            encoding="utf-8",
        )
        bundle = CdpFallbackProvider.parse_exports_dir(exp_dir)
        self.assertEqual(len(bundle["properties"]), 1)
        self.assertEqual(len(bundle["reservations"]), 1)
        self.assertEqual(bundle["reservations"][0]["guest_name"], "Anna Verdi")
        self.assertEqual(bundle["reservations"][0]["total_amount"], 450.0)

    def test_watcher_opt_in_hook(self) -> None:
        # 1. File assente -> None (0 impatto)
        self.assertIsNone(backoffice_watcher._load_kross_watcher_config(self.user_root))

        # 2. Enabled=false -> None
        cfg_path = workspace_paths.get_kross_config_path(user_root=self.user_root)
        cfg_path.write_text(json.dumps({"enabled": False, "provider": "mock", "watcher_sync_minutes": 30}), encoding="utf-8")
        self.assertIsNone(backoffice_watcher._load_kross_watcher_config(self.user_root))

        # 3. Enabled=true + provider=mock -> sync riuscito
        cfg_path.write_text(json.dumps({"enabled": True, "provider": "mock", "watcher_sync_minutes": 30}), encoding="utf-8")
        self.assertIsNotNone(backoffice_watcher._load_kross_watcher_config(self.user_root))
        res = backoffice_watcher._run_kross_sync_job(self.user_root, logging.getLogger("test_kross"))
        self.assertTrue(res["ok"])
        self.assertTrue(workspace_paths.get_kross_booking_db(user_root=self.user_root).is_file())


if __name__ == "__main__":
    unittest.main()
