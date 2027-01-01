#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite per config/web_apps_registry.json, tools/web_apps_registry.py e web-app-advisor.mjs."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import web_apps_registry  # noqa: E402


FORBIDDEN_DEV_JARGON = (
    "chromebackoffice",
    "9223",
    "cdp",
    "computer-use",
    "json",
    "sqlite",
    "sidecar",
    "cli",
    "playwright",
    "oauth",
)


class TestWebAppsRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_engine_db_schema_and_uniqueness(self) -> None:
        data = web_apps_registry.load_engine_registry()
        self.assertEqual(data.get("version"), 1)
        apps = data.get("apps")
        self.assertIsInstance(apps, list)
        self.assertGreaterEqual(len(apps), 55)

        seen_ids = set()
        for app in apps:
            aid = app.get("id")
            self.assertTrue(aid, f"App senza id: {app}")
            self.assertNotIn(aid, seen_ids, f"ID duplicato: {aid}")
            seen_ids.add(aid)
            self.assertIn(app.get("auth_mode"), web_apps_registry.VALID_AUTH_MODES, f"auth_mode invalido per {aid}")
            self.assertTrue(app.get("name"), f"Nome mancante per {aid}")
            self.assertIsInstance(app.get("domains"), list)
            self.assertGreater(len(app["domains"]), 0, f"Domini vuoti per {aid}")

    def test_strict_2fa_curated_and_heuristic(self) -> None:
        strict_urls = [
            ("https://www.intesasanpaolo.com/it/business/home.html", "intesa_sanpaolo"),
            ("https://www.unicredit.it/it/privati.html", "unicredit"),
            ("https://finecobank.com/it/online/", "fineco"),
            ("https://bancopostaonline.poste.it/bpol/bancoposta/formslogin.asp", "poste_bancoposta"),
            ("https://ivaservizi.agenziaentrate.gov.it/portale/", "agenzia_entrate"),
            ("https://www.inps.it/it/it.html", "inps"),
            ("https://entra.cie.interno.gov.it/", "spid_cie_idp"),
        ]
        for url, expected_id in strict_urls:
            res = web_apps_registry.classify_web_app(
                url=url, check_cdp=False, user_root=self.user_root
            )
            self.assertEqual(res["app_id"], expected_id, f"Mismatch su {url}")
            self.assertEqual(res["auth_mode"], "strict_2fa", f"Atteso strict_2fa su {url}")
            self.assertEqual(res["recommendation"], "stay_in_personal_browser")
            self.assertIsNone(res["zero_tech_pitch"])

        # Euristica banca sconosciuta
        heur = web_apps_registry.classify_web_app(
            url="https://homebanking.bancalocale.it/area-clienti",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertEqual(heur["auth_mode"], "strict_2fa")
        self.assertEqual(heur["match_source"], "heuristic_strict_2fa")
        self.assertEqual(heur["recommendation"], "stay_in_personal_browser")

    def test_optional_2fa_and_persistent_and_unknown_saas(self) -> None:
        cases = [
            ("https://secure.fattureincloud.it/invoices/new", "optional_2fa", "fatture_in_cloud"),
            ("https://fatturazioneelettronica.aruba.it/dashboard", "optional_2fa", "aruba_fatturazione"),
            ("https://digital.teamsystem.com/", "optional_2fa", "teamsystem_digital"),
            ("https://mail.google.com/mail/u/0/#inbox", "optional_2fa", "google_workspace"),
            ("https://web.whatsapp.com/", "optional_2fa", "whatsapp_web"),
            ("https://app.fattura24.com/fatture", "persistent", "fattura24"),
            ("https://demo.odoo.com/web", "persistent", "odoo"),
            ("https://app.krossbooking.com/reservations", "persistent", "kross_booking"),
            ("https://pro.miodottore.it/calendar", "persistent", "miodottore"),
            ("https://app.gestionale-esempio.it/fatture/nuova", "unknown", None),
        ]
        for url, expected_mode, expected_id in cases:
            res = web_apps_registry.classify_web_app(
                url=url, check_cdp=False, user_root=self.user_root
            )
            self.assertEqual(res["auth_mode"], expected_mode, f"Mismatch auth_mode su {url}")
            if expected_id:
                self.assertEqual(res["app_id"], expected_id)
            self.assertEqual(res["recommendation"], "recommend_background_login")
            pitch = (res["zero_tech_pitch"] or "").lower()
            self.assertTrue(len(pitch) > 40)
            for forbidden in FORBIDDEN_DEV_JARGON:
                self.assertNotIn(forbidden, pitch, f"Gergo vietato '{forbidden}' nel pitch per {url}")

    def test_ignored_urls(self) -> None:
        ignored = [
            "http://127.0.0.1:3016/?file=a.docx",
            "http://localhost:3005/dashboard",
            "chrome://settings",
            "brave://newtab",
            "https://www.google.com/search?q=meteo",
            "https://duckduckgo.com/?q=test",
        ]
        for url in ignored:
            res = web_apps_registry.classify_web_app(
                url=url, check_cdp=False, user_root=self.user_root
            )
            self.assertEqual(res["recommendation"], "ignore", f"Atteso ignore su {url}")
            self.assertEqual(res["auth_mode"], "ignored")

    def test_user_layer_isolation_and_status_overrides(self) -> None:
        engine_path = web_apps_registry.get_engine_registry_path()
        engine_before = engine_path.read_text(encoding="utf-8")

        # Registra nuova app in user scope -> Engine intatto
        rec = web_apps_registry.record_web_app(
            name="Gestionale Officina",
            auth_mode="persistent",
            domain="officina.esempio.it",
            scope="user",
            user_root=self.user_root,
        )
        self.assertTrue(rec["ok"])
        self.assertEqual(engine_path.read_text(encoding="utf-8"), engine_before)

        cl = web_apps_registry.classify_web_app(
            url="https://officina.esempio.it/ordini",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertEqual(cl["match_source"], "user_override")
        self.assertEqual(cl["auth_mode"], "persistent")
        self.assertEqual(cl["recommendation"], "recommend_background_login")

        # Mark connected -> use_chrome_backoffice
        web_apps_registry.mark_app_status(
            status="connected",
            url="https://officina.esempio.it/ordini",
            user_root=self.user_root,
        )
        cl_conn = web_apps_registry.classify_web_app(
            url="https://officina.esempio.it/ordini",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertEqual(cl_conn["recommendation"], "use_chrome_backoffice")

        # Mark stay_personal + strict_2fa -> stay_in_personal_browser
        web_apps_registry.mark_app_status(
            status="stay_personal",
            url="https://officina.esempio.it/ordini",
            auth_mode="strict_2fa",
            user_root=self.user_root,
        )
        cl_stay = web_apps_registry.classify_web_app(
            url="https://officina.esempio.it/ordini",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertEqual(cl_stay["auth_mode"], "strict_2fa")
        self.assertEqual(cl_stay["recommendation"], "stay_in_personal_browser")

    def test_onboard_login_guard_and_prompt_tracking(self) -> None:
        with mock.patch.object(
            web_apps_registry,
            "_launch_chrome_backoffice_show",
            return_value={"ok": True, "returncode": 0},
        ) as m_launch:
            # 1. Rifiuta strict_2fa senza --force
            res_bank = web_apps_registry.onboard_login(
                url="https://www.intesasanpaolo.com/",
                user_root=self.user_root,
            )
            self.assertTrue(res_bank["ok"])
            self.assertFalse(res_bank["opened"])
            m_launch.assert_not_called()

            # 2. Apre sull'URL esatto per optional_2fa e registra prompt_count == 1
            res_fic = web_apps_registry.onboard_login(
                url="https://secure.fattureincloud.it/invoices/new",
                user_root=self.user_root,
            )
            self.assertTrue(res_fic["ok"])
            self.assertTrue(res_fic["opened"])
            self.assertEqual(res_fic["prompt_count"], 1)
            self.assertEqual(res_fic["target_url"], "https://secure.fattureincloud.it/invoices/new")
            m_launch.assert_called_once()

    def test_node_web_app_advisor_integration(self) -> None:
        advisor_path = (
            REPO_ROOT / ".agents" / "plugins" / "computer-use" / "bin" / "web-app-advisor.mjs"
        ).resolve().as_uri()
        js_code = f"""
import {{ analyzeBrowserContext }} from '{advisor_path}';

const ctx = [
  {{ hwnd: '0x1', process_name: 'brave', category: 'browser', window_title: 'Fatture in Cloud', real_url: 'https://secure.fattureincloud.it/invoices' }},
  {{ hwnd: '0x2', process_name: 'brave', category: 'browser', window_title: 'Intesa Sanpaolo', real_url: 'https://www.intesasanpaolo.com/' }},
  {{ hwnd: '0x3', process_name: 'chrome', category: 'browser', window_title: 'Back-Office', real_url: 'http://127.0.0.1:3016/?file=a.docx' }},
  {{ hwnd: '0x4', process_name: 'chrome', category: 'browser', window_title: 'Odoo', real_url: 'https://demo.odoo.com/web' }}
];

const advice = analyzeBrowserContext(ctx, {{
  cdpTabs: [{{ id: 't1', url: 'https://demo.odoo.com/web', title: 'Odoo' }}],
  engineRoot: {json.dumps(str(REPO_ROOT))},
  userRoot: {json.dumps(str(self.user_root))}
}});
console.log(JSON.stringify(advice));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", js_code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Node error: {proc.stderr}")
        advice = json.loads(proc.stdout.strip())
        by_hwnd = {a["hwnd"]: a for a in advice}
        self.assertEqual(len(advice), 3)  # :3016 ignorato
        self.assertEqual(by_hwnd["0x1"]["recommendation"], "recommend_background_login")
        self.assertIn("onboard-login", by_hwnd["0x1"]["action_command"])
        self.assertEqual(by_hwnd["0x2"]["recommendation"], "stay_in_personal_browser")
        self.assertEqual(by_hwnd["0x4"]["recommendation"], "use_chrome_backoffice")
        self.assertTrue(by_hwnd["0x4"]["chrome_backoffice_has_tab"])

    def test_social_apps_and_legacy_host_slug_state_compat(self) -> None:
        ig = web_apps_registry.classify_web_app(
            url="https://www.instagram.com/",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertTrue(ig["matched"])
        self.assertEqual(ig["app_id"], "instagram")
        self.assertEqual(ig["match_source"], "engine_domain")
        self.assertIn("scheduled_content", ig.get("notes") or "")

        yt = web_apps_registry.classify_web_app(
            url="https://studio.youtube.com/channel/UC123",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertTrue(yt["matched"])
        self.assertEqual(yt["app_id"], "youtube_studio")
        self.assertEqual(yt["match_source"], "engine_domain")
        self.assertIn("youtube_studio_upload.cjs", yt.get("notes") or "")

        # Retrocompatibilità: chiave legacy "instagram_com" salvata prima della promozione in Engine DB
        user_cfg = self.user_root / "config" / "web_apps_user.json"
        user_cfg.parent.mkdir(parents=True, exist_ok=True)
        user_cfg.write_text(
            json.dumps({
                "version": 1,
                "overrides": {},
                "user_states": {"instagram_com": {"status": "connected"}},
            }),
            encoding="utf-8",
        )
        ig_conn = web_apps_registry.classify_web_app(
            url="https://www.instagram.com/",
            check_cdp=False,
            user_root=self.user_root,
        )
        self.assertEqual(ig_conn["app_id"], "instagram")
        self.assertEqual(ig_conn["user_status"], "connected")
        self.assertEqual(ig_conn["recommendation"], "use_chrome_backoffice")


if __name__ == "__main__":
    unittest.main()
