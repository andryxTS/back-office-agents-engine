#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite completa (stdlib unittest) per la disiscrizione proattiva mailing list."""

from __future__ import annotations

import datetime
import email
import email.policy
import email.utils
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
BRIDGE_DIR = ENGINE_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR), str(BRIDGE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mailing_list_manager as mlm  # noqa: E402
import workspace_paths  # noqa: E402
from sensors.email_sensor import _parse_message_to_signal  # noqa: E402
from sensors.mailing_list_sensor import MailingListDigestSensor  # noqa: E402
import rule_engine  # noqa: E402
import settings_bridge  # noqa: E402


def _make_user_root(tmp_dir: str) -> Path:
    ur = Path(tmp_dir) / "user_root"
    (ur / "config").mkdir(parents=True, exist_ok=True)
    (ur / "data").mkdir(parents=True, exist_ok=True)
    (ur / "runtime").mkdir(parents=True, exist_ok=True)
    (ur / "config" / "profilo_azienda.json").write_text(
        json.dumps(
            {
                "anagrafica": {"ragione_sociale": "Test Srl", "email": "info@azienda-test.it"},
                "canali_comunicazione": {
                    "email": {
                        "indirizzo_principale": "info@azienda-test.it",
                        "account": [{"alias": "principale", "email": "info@azienda-test.it"}],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return ur


def _build_eml_signal(
    *,
    sender: str = "Newsletter Shop <news@negozio-esempio.it>",
    subject: str = "Offerte della settimana",
    headers: dict | None = None,
    html_body: str = "",
    plain_body: str = "",
    in_rubrica: bool = False,
):
    msg = email.message.EmailMessage()
    msg["From"] = sender
    msg["To"] = "info@azienda-test.it"
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{abs(hash((sender, subject, html_body[:30])))}@negozio-esempio.it>"
    for k, v in (headers or {}).items():
        if isinstance(v, list):
            for item in v:
                msg[k] = item
        else:
            msg[k] = v
    if html_body:
        msg.set_content(plain_body or "Versione testuale")
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(plain_body or "Contenuto email")

    rubrica = [{"email": [email.utils.parseaddr(sender)[1]], "ruoli": ["cliente"], "attivo": True}] if in_rubrica else []
    return _parse_message_to_signal(
        msg=msg,
        account="principale",
        external_id="test:1",
        uid="101",
        uidvalidity="1",
        source_path="",
        rubrica=rubrica,
        replied_ids=set(),
    )


class TestMailingListManager(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = os.environ.get("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK")
        os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.ur = _make_user_root(self._tmp.name)

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK", None)
        else:
            os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = self._old_env
        self._tmp.cleanup()

    def test_default_config_enabled_and_gdpr_disabled(self) -> None:
        cfg = mlm.load_config(self.ur)
        self.assertTrue(cfg["enabled"])
        self.assertFalse(cfg["gdpr_notice_enabled"])
        self.assertEqual(cfg["max_attempts"], 3)
        self.assertEqual(cfg["grace_period_days"], 4)
        self.assertEqual(cfg["persistent_action"], "ignore")

    def test_footer_extraction_beyond_1200_chars_and_alt_email_detection(self) -> None:
        padding = "<p>" + ("Testo promozionale lungo. " * 120) + "</p>"
        footer = (
            '<div class="footer">'
            'Questa email è stata inviata a vecchia.casella@libero.it. '
            'Per domande scrivi a privacy@negozio-esempio.it. '
            '<a href="https://negozio-esempio.it/unsub?token=abc123">Disiscriviti dalla newsletter</a>'
            "</div>"
        )
        sig = _build_eml_signal(
            headers={
                "List-ID": "<promo.negozio-esempio.it>",
                "Delivered-To": ["info@azienda-test.it", "inoltro@vecchio-dominio.it"],
            },
            html_body=f"<html><body>{padding}{footer}</body></html>",
        )
        res = mlm.ingest_signal(self.ur, sig, skip_online=True)
        self.assertIsNotNone(res)
        rec = res["record"]
        self.assertEqual(rec["list_key"], "list_id:promo.negozio-esempio.it")
        self.assertEqual(rec["unsubscribe_url"], "https://negozio-esempio.it/unsub?token=abc123")
        self.assertIn("vecchia.casella@libero.it", rec["associated_alt_emails"])
        self.assertIn("inoltro@vecchio-dominio.it", rec["associated_alt_emails"])
        self.assertNotIn("privacy@negozio-esempio.it", rec["associated_alt_emails"])
        self.assertNotIn("info@azienda-test.it", rec["associated_alt_emails"])

        cfg_after = mlm.load_config(self.ur)
        alt_emails = {a["email"] for a in cfg_after["alternative_emails"]}
        self.assertIn("vecchia.casella@libero.it", alt_emails)
        self.assertIn("inoltro@vecchio-dominio.it", alt_emails)

    def test_protected_transactional_and_rubrica_never_ingested(self) -> None:
        sig_rub = _build_eml_signal(
            headers={"List-Unsubscribe": "<https://negozio-esempio.it/unsub>"},
            in_rubrica=True,
        )
        self.assertIsNone(mlm.ingest_signal(self.ur, sig_rub, skip_online=True))

        sig_pec = _build_eml_signal(
            sender="Ente <comunicazioni@pec.aruba.it>",
            headers={"List-Unsubscribe": "<https://pec.aruba.it/unsub>"},
        )
        self.assertIsNone(mlm.ingest_signal(self.ur, sig_pec, skip_online=True))

        sig_otp = _build_eml_signal(
            sender="Banca <noreply@banca-esempio.it>",
            subject="Il tuo codice di verifica OTP",
            plain_body="Usa questo codice di sicurezza 123456.",
            headers={"List-Unsubscribe": "<https://banca-esempio.it/prefs>"},
        )
        self.assertIsNone(mlm.ingest_signal(self.ur, sig_otp, skip_online=True))

    def test_antiphishing_gating_blocks_suspicious_links(self) -> None:
        sig_spam = _build_eml_signal(
            sender="Promo <promo@spam-finto.xyz>",
            headers={
                "List-Unsubscribe": "<https://bit.ly/fake-unsub>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                "Authentication-Results": "mx.test; spf=fail; dkim=fail",
            },
        )
        res = mlm.ingest_signal(self.ur, sig_spam, skip_online=True)
        self.assertIsNotNone(res)
        rec = res["record"]
        self.assertEqual(rec["safety_level"], "suspicious")
        self.assertIn("auth_fail", rec["safety_reasons"])
        self.assertIn("url_shortener", rec["safety_reasons"])

        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))
        store.set_status(rec["id"], "approved_queued")
        exec_res = mlm.execute_unsubscribe_batch(self.ur, list_ids=[rec["id"]], skip_browser_for_tests=True)
        self.assertEqual(exec_res["results"][0]["outcome"], "suspicious_blocked")

    def test_three_attempts_grace_period_and_abandoned_persistent(self) -> None:
        t0 = datetime.datetime(2026, 12, 1, 10, 0, 0)
        sig = _build_eml_signal(headers={"List-Unsubscribe": "<https://negozio-esempio.it/unsub>"})
        res0 = mlm.ingest_signal(self.ur, sig, skip_online=True, now_dt=t0)
        lid = res0["record"]["id"]
        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))

        store.record_attempt(lid, method="one_click_post", outcome="success", emails_used=["info@azienda-test.it"], grace_period_days=4, max_attempts=3, now_dt=t0)
        res_in_grace = mlm.ingest_signal(self.ur, sig, skip_online=True, now_dt=t0 + datetime.timedelta(days=2))
        self.assertEqual(res_in_grace["transition"], "within_grace_ignored")
        self.assertEqual(store.get_by_id(lid)["status"], "unsubscribed_grace")
        self.assertEqual(store.get_by_id(lid)["attempt_count"], 1)

        res_after_grace = mlm.ingest_signal(self.ur, sig, skip_online=True, now_dt=t0 + datetime.timedelta(days=5))
        self.assertEqual(res_after_grace["transition"], "reopened_after_grace")
        self.assertEqual(store.get_by_id(lid)["status"], "pending_review")

        t2 = t0 + datetime.timedelta(days=6)
        store.record_attempt(lid, method="browser_script", outcome="success", emails_used=["info@azienda-test.it"], grace_period_days=4, max_attempts=3, now_dt=t2)
        t3 = t2 + datetime.timedelta(days=5)
        store.record_attempt(lid, method="browser_script", outcome="success", emails_used=["info@azienda-test.it"], grace_period_days=4, max_attempts=3, now_dt=t3)
        self.assertEqual(store.get_by_id(lid)["attempt_count"], 3)

        res_abandon = mlm.ingest_signal(self.ur, sig, skip_online=True, now_dt=t3 + datetime.timedelta(days=5))
        self.assertEqual(res_abandon["transition"], "abandoned_after_max_attempts")
        self.assertEqual(store.get_by_id(lid)["status"], "abandoned_persistent")

        res_kept = mlm.ingest_signal(self.ur, sig, skip_online=True, now_dt=t3 + datetime.timedelta(days=10))
        self.assertEqual(res_kept["transition"], "kept_abandoned_persistent")
        self.assertEqual(len(store.get_pending_for_digest()), 0)
        self.assertEqual(len(store.get_persistent_lists()), 1)

    def test_tier1_one_click_post_and_ssrf_guard(self) -> None:
        received_bodies: list[bytes] = []

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                received_bodies.append(self.rfile.read(length))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK")

            def log_message(self, format, *args) -> None:
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            ok_blocked, reason_blocked = mlm._execute_tier1_one_click(f"http://127.0.0.1:{port}/unsub")
            self.assertFalse(ok_blocked)
            self.assertIn("url_blocked", reason_blocked)

            ok_test, _msg_test = mlm._execute_tier1_one_click(
                f"http://127.0.0.1:{port}/unsub",
                allow_loopback_for_tests=True,
            )
            self.assertTrue(ok_test)
            self.assertEqual(received_bodies, [b"List-Unsubscribe=One-Click"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_daily_digest_sensor_once_per_day_and_rule_engine_passthrough(self) -> None:
        now_17 = datetime.datetime(2026, 12, 10, 17, 0, 0)
        now_1830 = datetime.datetime(2026, 12, 10, 18, 30, 0)

        self.assertEqual(MailingListDigestSensor(self.ur, now_dt=now_1830).poll()["signals"], [])

        sig = _build_eml_signal(headers={"List-Unsubscribe": "<https://negozio-esempio.it/unsub>"})
        mlm.ingest_signal(self.ur, sig, skip_online=True)

        self.assertEqual(MailingListDigestSensor(self.ur, now_dt=now_17).poll()["signals"], [])

        out = MailingListDigestSensor(self.ur, now_dt=now_1830).poll()
        self.assertEqual(len(out["signals"]), 1)
        digest_sig = out["signals"][0]
        self.assertEqual(digest_sig.source, "mailing_list_digest")

        ev = rule_engine.evaluate_signal(digest_sig, rule_engine.DEFAULT_WATCHER_RULES)
        self.assertEqual(ev["decision"], "matched")
        self.assertEqual(ev["action"], "notify_only")

        self.assertEqual(MailingListDigestSensor(self.ur, now_dt=now_1830 + datetime.timedelta(minutes=20)).poll()["signals"], [])

    def test_newsletter_digest_disabled_on_remote_telegram_by_default(self) -> None:
        import backoffice_watcher as bw
        import state_store

        cfg_default = mlm.load_config(self.ur)
        self.assertFalse(cfg_default.get("notify_on_telegram", False))

        sig = _build_eml_signal(headers={"List-Unsubscribe": "<https://negozio-esempio.it/unsub>"})
        mlm.ingest_signal(self.ur, sig, skip_online=True)

        now_1830 = datetime.datetime(2026, 12, 10, 18, 30, 0)
        store_rem = state_store.WatcherStateStore(self.ur / "runtime" / "watcher_remote_test.sqlite")
        bridge_dir = self.ur / "runtime" / "tg_bridge_test"
        res_rem = bw.poll_proactive_once(
            user_root=self.ur,
            store=store_rem,
            rules_cfg=rule_engine.DEFAULT_WATCHER_RULES,
            dry_run=False,
            no_notify=True,
            remote_telegram=True,
            bridge_state_dir=bridge_dir,
            run_scheduled=False,
            run_calendar=False,
            run_digest=True,
            run_mailing_lists=True,
            now_dt=now_1830,
        )
        self.assertTrue(res_rem["sensors"].get("mailing_list_digest", {}).get("skipped_remote_telegram"))
        self.assertEqual(res_rem["total_scanned"], 0)
        self.assertEqual(res_rem["wakeups"], [])

        # On PC (remote_telegram=False) it still emits normally
        store_pc = state_store.WatcherStateStore(self.ur / "runtime" / "watcher_pc_test.sqlite")
        res_pc = bw.poll_proactive_once(
            user_root=self.ur,
            store=store_pc,
            rules_cfg=rule_engine.DEFAULT_WATCHER_RULES,
            dry_run=False,
            no_notify=True,
            remote_telegram=False,
            run_scheduled=False,
            run_calendar=False,
            run_digest=False,
            run_mailing_lists=True,
            now_dt=now_1830,
        )
        self.assertEqual(res_pc["total_scanned"], 1)
        self.assertEqual(res_pc["results"][0]["source"], "mailing_list_digest")

        # If explicitly opted in via notify_on_telegram=True, remote_telegram can emit
        cfg_on = mlm.load_config(self.ur)
        cfg_on["notify_on_telegram"] = True
        mlm.save_config(self.ur, cfg_on)
        now_next_day = datetime.datetime(2026, 12, 11, 18, 30, 0)
        res_rem_on = bw.poll_proactive_once(
            user_root=self.ur,
            store=store_rem,
            rules_cfg=rule_engine.DEFAULT_WATCHER_RULES,
            dry_run=False,
            no_notify=True,
            remote_telegram=True,
            bridge_state_dir=bridge_dir,
            run_scheduled=False,
            run_calendar=False,
            run_digest=False,
            run_mailing_lists=True,
            now_dt=now_next_day,
        )
        self.assertEqual(res_rem_on["total_scanned"], 1)
        self.assertEqual(len(res_rem_on["wakeups"]), 1)
        self.assertTrue(res_rem_on["wakeups"][0].get("queued_telegram"))

    def test_gdpr_draft_disabled_by_default_and_safe_draft_when_enabled(self) -> None:
        sig = _build_eml_signal(headers={"List-Unsubscribe": "<https://negozio-esempio.it/unsub>"})
        rec = mlm.ingest_signal(self.ur, sig, skip_online=True)["record"]

        res_off = mlm.prepare_gdpr_draft(self.ur, rec["id"])
        self.assertFalse(res_off["ok"])

        cfg = mlm.load_config(self.ur)
        cfg["gdpr_notice_enabled"] = True
        mlm.save_config(self.ur, cfg)
        res_on = mlm.prepare_gdpr_draft(self.ur, rec["id"])
        self.assertTrue(res_on["ok"])
        eml_p = Path(res_on["eml_path"])
        self.assertTrue(eml_p.is_file())
        raw_txt = eml_p.read_text(encoding="utf-8", errors="replace")
        self.assertIn("X-Unsent: 1", raw_txt)
        self.assertIn("Art. 21", raw_txt)

    def test_settings_bridge_mailing_lists_actions(self) -> None:
        r_add_wl = settings_bridge.action_manage_mailing_lists({
            "user_root": str(self.ur),
            "op": "add_whitelist",
            "pattern": "@trusted-partner.it",
        })
        self.assertTrue(r_add_wl["ok"])
        self.assertTrue(any(w["pattern"] == "@trusted-partner.it" for w in r_add_wl["mailing_lists"]["config"]["whitelist"]))

        r_add_alt = settings_bridge.action_manage_mailing_lists({
            "user_root": str(self.ur),
            "op": "add_alt_email",
            "email": "vecchia@libero.it",
        })
        self.assertTrue(r_add_alt["ok"])
        self.assertTrue(any(a["email"] == "vecchia@libero.it" for a in r_add_alt["mailing_lists"]["config"]["alternative_emails"]))

        r_save = settings_bridge.action_manage_mailing_lists({
            "user_root": str(self.ur),
            "op": "save_settings",
            "daily_digest_time": "19:30",
            "persistent_action": "move_spam",
            "gdpr_notice_enabled": True,
        })
        self.assertTrue(r_save["ok"])
        self.assertEqual(r_save["mailing_lists"]["config"]["daily_digest_time"], "19:30")
        self.assertEqual(r_save["mailing_lists"]["config"]["persistent_action"], "move_spam")
        self.assertTrue(r_save["mailing_lists"]["config"]["gdpr_notice_enabled"])

    def test_notifications_ui_mailing_list_email_open(self) -> None:
        import urllib.request
        from unittest import mock

        import email_tool
        import notifications_ui
        import state_store

        # 1. HTML del Centro Notifiche contiene i link cliccabili nella vista Newsletter da gestire
        self.assertIn("api/mailing-lists/email-open?id=", notifications_ui._HTML_PAGE)
        self.assertIn(".ml-email-link", notifications_ui._HTML_PAGE)

        # 2. Inserisci una newsletter con UID e account
        sig = _build_eml_signal(
            sender="news@negozio-esempio.it",
            subject="Novità di primavera",
            headers={"List-Unsubscribe": "<https://negozio-esempio.it/unsub>"},
        )
        sig.uid = "4242"
        rec = mlm.ingest_signal(self.ur, sig, skip_online=True)["record"]
        lid = int(rec["id"])

        store = state_store.WatcherStateStore(self.ur / "data" / "watcher_state.sqlite")
        rules_path = self.ur / "config" / "watcher_rules.json"
        server = notifications_ui.NotificationsUIServer(
            store=store,
            rules_path=rules_path,
            user_root=self.ur,
            port=0,
            dry_run=False,
        )
        base_url = server.start().rstrip("/")

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        raw_eml = b"From: news@negozio-esempio.it\r\nSubject: Novita di primavera\r\n\r\nContenuto newsletter\r\n"

        try:
            with mock.patch.object(
                email_tool,
                "fetch_raw_email",
                return_value=("4242", raw_eml, {}),
            ) as mock_fetch:
                # 3a. GET valido con :3016 raggiungibile -> 302 verso :3016/?file=... + cache locale + mark_seen=False
                with mock.patch.object(server, "_is_archive_server_reachable", return_value=True):
                    try:
                        opener.open(f"{base_url}/api/mailing-lists/email-open?id={lid}", timeout=5)
                        self.fail("Atteso redirect 302")
                    except urllib.error.HTTPError as exc:
                        self.assertEqual(exc.code, 302)
                        loc = exc.headers.get("Location") or ""
                        self.assertIn("http://127.0.0.1:3016/?file=", loc)
                        self.assertIn(f"ml_{lid}_uid_4242.eml", loc)
                mock_fetch.assert_called_once()
                _, kwargs = mock_fetch.call_args
                self.assertFalse(kwargs.get("mark_seen", True))
                cached = self.ur / "runtime" / "email_cache" / f"ml_{lid}_uid_4242.eml"
                self.assertTrue(cached.is_file())
                self.assertEqual(cached.read_bytes(), raw_eml)

                # 3b. GET valido con :3016 offline -> 200 HTML anteprima autonoma (zero ERR_CONNECTION_REFUSED)
                with mock.patch.object(server, "_is_archive_server_reachable", return_value=False):
                    with opener.open(f"{base_url}/api/mailing-lists/email-open?id={lid}", timeout=5) as resp_html:
                        self.assertEqual(resp_html.status, 200)
                        self.assertIn("text/html", resp_html.headers.get("Content-Type", ""))
                        body_txt = resp_html.read().decode("utf-8")
                        self.assertIn("Novita di primavera", body_txt)
                        self.assertIn("Contenuto newsletter", body_txt)

                # 3c. GET ?inline=1 -> sempre 200 HTML anche se :3016 è raggiungibile
                with mock.patch.object(server, "_is_archive_server_reachable", return_value=True):
                    with opener.open(f"{base_url}/api/mailing-lists/email-open?id={lid}&inline=1", timeout=5) as resp_inl:
                        self.assertEqual(resp_inl.status, 200)
                        self.assertIn("text/html", resp_inl.headers.get("Content-Type", ""))

            # 4. GET senza id -> 400
            with self.assertRaises(urllib.error.HTTPError) as ctx_400:
                opener.open(f"{base_url}/api/mailing-lists/email-open", timeout=5)
            self.assertEqual(ctx_400.exception.code, 400)

            # 5. GET con id inesistente -> 404 JSON e 404 HTML se Accept: text/html
            with self.assertRaises(urllib.error.HTTPError) as ctx_404_json:
                opener.open(f"{base_url}/api/mailing-lists/email-open?id=999999", timeout=5)
            self.assertEqual(ctx_404_json.exception.code, 404)
            self.assertIn("application/json", ctx_404_json.exception.headers.get("Content-Type", ""))

            req_html = urllib.request.Request(
                f"{base_url}/api/mailing-lists/email-open?id=999999",
                headers={"Accept": "text/html"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_404_html:
                opener.open(req_html, timeout=5)
            self.assertEqual(ctx_404_html.exception.code, 404)
            self.assertIn("text/html", ctx_404_html.exception.headers.get("Content-Type", ""))
        finally:
            server.stop()

    def test_iliad_amazonses_upstream_dmarc_fail_not_suspicious(self) -> None:
        sig = _build_eml_signal(
            sender="noreply@email.iliad.it",
            subject="Programmi per le feste?",
            headers={
                "Authentication-Results": (
                    "amazonses.com; spf=none client-ip=83.158.10.21; "
                    "envelope-from=noreply@email.iliad.it; dmarc=fail header.from=email.iliad.it;"
                ),
                "Received-SPF": "none (spfCheck: 83.158.10.21 is neither permitted nor denied)",
                "DKIM-Signature": "v=1; a=rsa-sha256; d=email.iliad.it; s=sel1 ; v=1; a=rsa-sha256; d=amazonses.com; s=sel2",
            },
        )
        level, reasons = mlm.evaluate_list_safety(
            sig,
            "https://www.iliad.it/account/unsubscribe?login=67071618&type=2&hash=abc",
            skip_online=True,
        )
        self.assertEqual(level, "safe")
        self.assertEqual(reasons, [])

    def test_forwarding_spf_fail_with_dkim_pass_not_suspicious(self) -> None:
        sig = _build_eml_signal(
            sender="news@negozio-esempio.it",
            subject="Offerta settimanale",
            headers={
                "Authentication-Results": "mx.netsons.net; spf=fail smtp.mailfrom=negozio-esempio.it; dkim=pass header.d=negozio-esempio.it",
            },
        )
        level, reasons = mlm.evaluate_list_safety(
            sig,
            "https://negozio-esempio.it/unsubscribe",
            skip_online=True,
        )
        self.assertEqual(level, "safe")
        self.assertEqual(reasons, [])

    def test_receiving_mta_dmarc_fail_unaligned_remains_suspicious(self) -> None:
        sig = _build_eml_signal(
            sender="promo@banca-finta.it",
            subject="Verifica subito",
            headers={
                "Authentication-Results": "mx.netsons.net; spf=fail; dmarc=fail header.from=banca-finta.it",
            },
        )
        level, reasons = mlm.evaluate_list_safety(
            sig,
            "https://evil-tracker.xyz/unsub",
            skip_online=True,
        )
        self.assertEqual(level, "suspicious")
        self.assertIn("auth_fail", reasons)

    def test_google_account_security_alert_protected_even_with_one_click(self) -> None:
        sig = _build_eml_signal(
            sender="noreply-accounts@google.com",
            subject="Hai condiviso alcuni dati dell'Account Google con Nuance Labs",
            headers={
                "List-ID": "<98b5bb09ff6ac9c617e21f7ba54977101832eb6f2a63fd56caa2f008f240e7f6@google.com>",
                "List-Unsubscribe": "<https://myaccount.google.com/communication-preferences/auto/unsubscribe/gt/abc>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            },
        )
        cfg = mlm.load_config(self.ur)
        self.assertIsNotNone(mlm.is_protected_transactional(sig, cfg))
        self.assertIsNone(mlm.ingest_signal(self.ur, sig, skip_online=True))

    def test_pre_dkim_auth_results_from_any_relay_ignored_by_header_order(self) -> None:
        import email.policy
        from sensors import email_sensor

        raw_eml = (
            "Received: from relay.azienda-esempio.it by mx.ricevente.it\r\n"
            "DKIM-Signature: v=1; a=rsa-sha256; d=azienda-esempio.it; s=sel1; b=abc\r\n"
            "Authentication-Results: custom-internal-relay.local; spf=none; dmarc=fail header.from=azienda-esempio.it\r\n"
            "From: Azienda Esempio <news@mail.azienda-esempio.it>\r\n"
            "To: info@esempio.it\r\n"
            "Subject: Novita di stagione\r\n"
            "List-Unsubscribe: <https://www.azienda-esempio.it/unsubscribe?id=1>\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "\r\n"
            "Contenuto newsletter\r\n"
        ).encode("utf-8")
        msg = email.message_from_bytes(raw_eml, policy=email.policy.default)
        sig = email_sensor._parse_message_to_signal(
            msg=msg,
            account="test_acc",
            external_id="uid:999",
            uid="999",
            uidvalidity="1",
            source_path="",
            rubrica=[],
            replied_ids=set(),
        )
        self.assertNotIn("Authentication-Results", sig.headers)
        level, reasons = mlm.evaluate_list_safety(
            sig,
            "https://www.azienda-esempio.it/unsubscribe?id=1",
            skip_online=True,
        )
        self.assertEqual(level, "safe")
        self.assertEqual(reasons, [])

    def test_receiving_mta_dmarc_fail_on_aligned_https_downgraded_to_caution(self) -> None:
        sig = _build_eml_signal(
            sender="news@mail.azienda-esempio.it",
            subject="Catalogo primavera",
            headers={
                "Authentication-Results": "mx.ricevente.it; spf=fail; dmarc=fail header.from=mail.azienda-esempio.it",
            },
        )
        level, reasons = mlm.evaluate_list_safety(
            sig,
            "https://www.azienda-esempio.it/unsubscribe",
            skip_online=True,
        )
        self.assertEqual(level, "caution")
        self.assertIn("auth_fail_aligned", reasons)

    def test_generic_saas_account_security_notification_protected(self) -> None:
        sig = _build_eml_signal(
            sender="no-reply@accounts.servizio-esempio.com",
            subject="Nuovo accesso dal tuo dispositivo",
            headers={
                "List-ID": "<alerts.servizio-esempio.com>",
                "List-Unsubscribe": "<https://servizio-esempio.com/settings/notifications>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            },
        )
        cfg = mlm.load_config(self.ur)
        self.assertIsNotNone(mlm.is_protected_transactional(sig, cfg))
        self.assertIsNone(mlm.ingest_signal(self.ur, sig, skip_online=True))

    def test_resolve_node_exe_fnm_and_env_override(self) -> None:
        from unittest import mock

        fake_appdata = Path(self._tmp.name) / "appdata"
        fnm_v18 = fake_appdata / "fnm" / "node-versions" / "v18.19.0" / "installation"
        fnm_v20 = fake_appdata / "fnm" / "node-versions" / "v20.20.2" / "installation"
        fnm_v18.mkdir(parents=True, exist_ok=True)
        fnm_v20.mkdir(parents=True, exist_ok=True)
        (fnm_v18 / "node.exe").write_text("", encoding="utf-8")
        (fnm_v20 / "node.exe").write_text("", encoding="utf-8")
        (fnm_v20 / "npm.cmd").write_text("", encoding="utf-8")
        (fnm_v20 / "npx.cmd").write_text("", encoding="utf-8")

        fake_override = Path(self._tmp.name) / "custom_node" / "node.exe"
        fake_override.parent.mkdir(parents=True, exist_ok=True)
        fake_override.write_text("", encoding="utf-8")
        (fake_override.parent / "npx.cmd").write_text("", encoding="utf-8")

        clean_env = {
            "APPDATA": str(fake_appdata),
            "LOCALAPPDATA": str(Path(self._tmp.name) / "empty_local"),
            "ProgramFiles": str(Path(self._tmp.name) / "empty_pf"),
            "USERPROFILE": str(Path(self._tmp.name) / "empty_home"),
        }
        with mock.patch.object(workspace_paths.sys, "platform", "win32"), \
             mock.patch.object(workspace_paths.shutil, "which", return_value=None), \
             mock.patch.dict(os.environ, clean_env, clear=True):
            found_node = workspace_paths.resolve_node_exe("node")
            self.assertEqual(Path(found_node or ""), fnm_v20 / "node.exe")
            found_npm = workspace_paths.resolve_node_exe("npm")
            self.assertEqual(Path(found_npm or ""), fnm_v20 / "npm.cmd")

        with mock.patch.object(workspace_paths.sys, "platform", "win32"), \
             mock.patch.object(workspace_paths.shutil, "which", return_value=None), \
             mock.patch.dict(os.environ, {**clean_env, "BACKOFFICE_NODE_EXE": str(fake_override)}, clear=True):
            self.assertEqual(Path(workspace_paths.resolve_node_exe("node") or ""), fake_override)
            self.assertEqual(Path(workspace_paths.resolve_node_exe("npx") or ""), fake_override.parent / "npx.cmd")

    def test_env_error_does_not_increment_attempt_count(self) -> None:
        sig = _build_eml_signal(
            sender="Portal Alerts <alerts@portale-test.it>",
            headers={"List-Unsubscribe": "<https://portale-test.it/unsubscribe>"},
        )
        res = mlm.ingest_signal(self.ur, sig, skip_online=True)
        self.assertIsNotNone(res)
        lid = int(res["record"]["id"])
        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))

        for _ in range(4):
            updated = store.record_attempt(
                lid,
                method="browser_script",
                outcome="env_error",
                emails_used=["info@azienda-test.it"],
                target_url="https://portale-test.it/unsubscribe",
                detail="Browser automatico temporaneamente non disponibile.",
            )
            self.assertIsNotNone(updated)
            self.assertEqual(updated["attempt_count"], 0)
            self.assertEqual(updated["status"], "pending_review")

    def test_tier3_missing_node_returns_env_error_without_burning_attempt(self) -> None:
        from unittest import mock

        sig = _build_eml_signal(
            sender="Web News <news@sito-web-only.it>",
            headers={"List-Unsubscribe": "<https://sito-web-only.it/unsub>"},
        )
        res = mlm.ingest_signal(self.ur, sig, skip_online=True)
        self.assertIsNotNone(res)
        lid = int(res["record"]["id"])

        with mock.patch.object(workspace_paths, "resolve_node_exe", return_value=None):
            batch_res = mlm.execute_unsubscribe_batch(self.ur, list_ids=[lid])

        self.assertTrue(batch_res["ok"])
        self.assertEqual(batch_res["succeeded"], 0)
        self.assertEqual(len(batch_res["results"]), 1)
        row_res = batch_res["results"][0]
        self.assertEqual(row_res["outcome"], "env_error")
        self.assertNotIn("WinError", row_res.get("detail", ""))

        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))
        rec = store.get_by_id(lid)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["attempt_count"], 0)
        self.assertEqual(rec["status"], "pending_review")

    def test_notifications_ui_mailing_list_draft_state_preserved_on_rerender(self) -> None:
        import re
        import shutil
        import subprocess
        import notifications_ui

        html = notifications_ui._HTML_PAGE
        for snippet in (
            "const mlDraftDecisions = {};",
            "const mlDraftCleanup = {};",
            "function setMlDraftDecision(",
            "function setMlDraftCleanup(",
            'onchange="setMlDraftDecision(${evId}, ${lid}, this.value)"',
            'onchange="setMlDraftCleanup(${evId}, this.checked)"',
            "function computeRenderViewState(data)",
        ):
            self.assertIn(snippet, html)

        node_exe = shutil.which("node") or workspace_paths.resolve_node_exe("node")
        if not node_exe:
            self.skipTest("node non disponibile per verifica JS")

        m_script = re.search(r"<script[^>]*>(.*)</script>", html, re.S)
        self.assertIsNotNone(m_script)
        js_src = m_script.group(1)

        with tempfile.TemporaryDirectory() as td:
            js_file = Path(td) / "check_ui.js"
            js_file.write_text(js_src, encoding="utf-8")
            chk = subprocess.run(
                [str(node_exe), "--check", str(js_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(chk.returncode, 0, f"Errore sintassi JS in notifications_ui.py:\n{chk.stderr}")

            m_fn = re.search(
                r"(function setMlDraftDecision\(.*?\nfunction renderMailingListDigestDetail\(ev\)\s*\{.*?\n\})",
                js_src,
                re.S,
            )
            self.assertIsNotNone(m_fn, "Impossibile estrarre renderMailingListDigestDetail da _HTML_PAGE")

            # Estrai e testa funzionalmente mlDraftDecisions + mlDraftCleanup + renderMailingListDigestDetail
            harness = (
                "const assert = require('assert');\n"
                "function esc(s) { return String(s ?? '').replace(/[&<>\"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c])); }\n"
                "function svgIcon() { return ''; }\n"
                "function apiUrl(p) { return '/' + p; }\n"
                "const mlDraftDecisions = {};\n"
                "const mlDraftCleanup = {};\n"
                + m_fn.group(1)
                + """
const baseEv = {
  id: 42,
  title: 'Newsletter',
  payload: {
    signal: {
      metadata: {
        cleanup_old_emails_default: false,
        items: [{ id: 7, sender_name: 'Shop', sender_email: 'news@shop.it', last_subject: 'Promo', seen_count: 1, safety_level: 'safe' }]
      }
    },
    ml_execution: null
  }
};

setMlDraftDecision(42, 7, 'whitelist');
setMlDraftCleanup(42, true);
const draftHtml = renderMailingListDigestDetail(baseEv);
assert.ok(/value="whitelist"\\s+checked/.test(draftHtml), 'whitelist deve restare checked dopo re-render');
assert.ok(!/value="unsubscribe"\\s+checked/.test(draftHtml), 'unsubscribe non deve essere checked');
assert.ok(/id="ml-cleanup-old-42"\\s+checked/.test(draftHtml), 'checkbox cleanup deve restare checked');

const lockedEv = JSON.parse(JSON.stringify(baseEv));
lockedEv.payload.ml_execution = { status: 'completed', decisions: { '7': 'unsubscribe' }, cleanup_old_emails: false, results: [] };
const lockedHtml = renderMailingListDigestDetail(lockedEv);
assert.ok(/value="unsubscribe"\\s+checked/.test(lockedHtml), 'con isLocked deve prevalere savedChoice');
assert.ok(!/value="whitelist"\\s+checked/.test(lockedHtml), 'con isLocked il draft non deve prevalere');
assert.ok(!/id="ml-cleanup-old-42"\\s+checked/.test(lockedHtml), 'con isLocked deve prevalere cleanup_old_emails server');
console.log('OK');
"""
            )
            harness_file = Path(td) / "test_ml_draft.js"
            harness_file.write_text(harness, encoding="utf-8")
            run_res = subprocess.run(
                [str(node_exe), str(harness_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(run_res.returncode, 0, f"Test JS fallito:\n{run_res.stderr}\n{run_res.stdout}")
            self.assertIn("OK", run_res.stdout)

    def test_ambiguous_needs_ai_sets_manual_check_and_migrates_in_progress(self) -> None:
        sig = _build_eml_signal(
            sender="Bing <bingwb@microsoft.com>",
            headers={"List-Unsubscribe": "<https://www.bing.com/webmasters/settings/communicationperf>"},
        )
        res = mlm.ingest_signal(self.ur, sig, skip_online=True)
        self.assertIsNotNone(res)
        lid = int(res["record"]["id"])
        db_path = workspace_paths.get_mailing_lists_db(user_root=self.ur)
        store = mlm.MailingListStore(db_path)

        updated = store.record_attempt(
            lid,
            method="browser_script",
            outcome="ambiguous_needs_ai",
            emails_used=["info@azienda-test.it"],
            target_url="https://www.bing.com/webmasters/settings/communicationperf",
            detail="Pagina non riconosciuta automaticamente.",
        )
        self.assertIsNotNone(updated)
        self.assertEqual(updated["status"], "manual_check")
        self.assertEqual(updated["attempt_count"], 0)
        self.assertEqual(store.get_stats()["manual_check"], 1)

        # Simula una riga legacy ferma in 'in_progress' e verifica migrazione idempotente
        with store._connect() as conn:
            conn.execute("UPDATE mailing_lists SET status = 'in_progress' WHERE id = ?", (lid,))
        store_reloaded = mlm.MailingListStore(db_path)
        migrated = store_reloaded.get_by_id(lid)
        self.assertIsNotNone(migrated)
        self.assertEqual(migrated["status"], "manual_check")
        self.assertEqual(store_reloaded.get_stats()["manual_check"], 1)

    def test_resolve_safe_unsubscribe_url_guards(self) -> None:
        self.assertFalse(mlm.resolve_safe_unsubscribe_url(None)[0])
        ok_susp, _u_s, msg_s = mlm.resolve_safe_unsubscribe_url(
            {"safety_level": "suspicious", "unsubscribe_url": "https://esempio.it/unsub"}
        )
        self.assertFalse(ok_susp)
        self.assertIn("sospetto", msg_s.lower())

        for bad_url in ("", "javascript:alert(1)", "http://127.0.0.1:8080/unsub", "http://192.168.1.1/unsub"):
            ok_b, _u_b, _m_b = mlm.resolve_safe_unsubscribe_url(
                {"safety_level": "safe", "unsubscribe_url": bad_url}
            )
            self.assertFalse(ok_b, f"URL non sicuro avrebbe dovuto essere bloccato: {bad_url!r}")

        ok_g, u_g, msg_g = mlm.resolve_safe_unsubscribe_url(
            {"safety_level": "safe", "unsubscribe_url": "https://negozio-esempio.it/unsub?t=1"}
        )
        self.assertTrue(ok_g)
        self.assertEqual(u_g, "https://negozio-esempio.it/unsub?t=1")
        self.assertEqual(msg_g, "")

    def test_notifications_ui_manual_unsubscribe_endpoints_and_render(self) -> None:
        import re
        import shutil
        import subprocess
        import urllib.error
        import urllib.request
        from unittest import mock

        import notifications_ui
        import state_store

        sig_safe = _build_eml_signal(
            sender="Bing <bingwb@microsoft.com>",
            subject="Performance report",
            headers={"List-Unsubscribe": "<https://www.bing.com/webmasters/settings/communicationperf>"},
        )
        lid_safe = int(mlm.ingest_signal(self.ur, sig_safe, skip_online=True)["record"]["id"])

        sig_susp = _build_eml_signal(
            sender="Promo <promo@spam-finto.xyz>",
            headers={
                "List-Unsubscribe": "<https://bit.ly/fake-unsub>",
                "Authentication-Results": "mx.test; spf=fail; dkim=fail",
            },
        )
        lid_susp = int(mlm.ingest_signal(self.ur, sig_susp, skip_online=True)["record"]["id"])

        ml_store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))
        ml_store.record_attempt(
            lid_safe,
            method="browser_script",
            outcome="ambiguous_needs_ai",
            emails_used=["info@azienda-test.it"],
            target_url="https://www.bing.com/webmasters/settings/communicationperf",
            detail="Pagina non riconosciuta automaticamente.",
        )

        store = state_store.WatcherStateStore(self.ur / "data" / "watcher_state.sqlite")
        ev_id, _ = store.record_event(
            source="mailing_list_digest",
            account="local",
            external_id="ml_test_manual_resolve",
            title="Newsletter da gestire (1)",
            action="notify_only",
            rule_id="proactive_mailing_list_digest",
            status="read",
            wakeup_status="none",
            launch_url="",
            payload={
                "ml_execution": {
                    "status": "completed",
                    "decisions": {str(lid_safe): "unsubscribe"},
                    "processed": 1,
                    "succeeded": 0,
                    "failed": 1,
                    "cleaned_old_emails": 0,
                    "results": [
                        {
                            "id": lid_safe,
                            "sender": "bingwb@microsoft.com",
                            "method": "browser_script",
                            "outcome": "ambiguous_needs_ai",
                            "detail": "Pagina non riconosciuta automaticamente.",
                            "url": "https://www.bing.com/webmasters/settings/communicationperf",
                        }
                    ],
                    "message": "Completato: disiscrizione riuscita su 0 di 1 newsletter.",
                }
            },
        )

        rules_path = self.ur / "config" / "watcher_rules.json"
        server = notifications_ui.NotificationsUIServer(
            store=store,
            rules_path=rules_path,
            user_root=self.ur,
            port=0,
            dry_run=False,
        )
        base_url = server.start().rstrip("/")

        def _post(endpoint: str, body: dict):
            req = urllib.request.Request(
                f"{base_url}{endpoint}",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            return urllib.request.urlopen(req, timeout=5)

        try:
            with mock.patch.object(notifications_ui.webbrowser, "open", return_value=True) as mock_open:
                with _post("/api/mailing-lists/open-unsubscribe", {"id": lid_safe}) as resp_ok:
                    self.assertEqual(resp_ok.status, 200)
                    data_ok = json.loads(resp_ok.read().decode("utf-8"))
                    self.assertTrue(data_ok["ok"])
                    self.assertEqual(data_ok["url"], "https://www.bing.com/webmasters/settings/communicationperf")
                mock_open.assert_called_once_with("https://www.bing.com/webmasters/settings/communicationperf")

                with self.assertRaises(urllib.error.HTTPError) as ctx_403:
                    _post("/api/mailing-lists/open-unsubscribe", {"id": lid_susp})
                self.assertEqual(ctx_403.exception.code, 403)

                with self.assertRaises(urllib.error.HTTPError) as ctx_404:
                    _post("/api/mailing-lists/open-unsubscribe", {"id": 999999})
                self.assertEqual(ctx_404.exception.code, 404)

            with _post(
                "/api/mailing-lists/manual-resolve",
                {"event_id": ev_id, "id": lid_safe, "status": "unsubscribed_grace"},
            ) as resp_res:
                self.assertEqual(resp_res.status, 200)
                data_res = json.loads(resp_res.read().decode("utf-8"))
                self.assertTrue(data_res["ok"])

            rec_after = ml_store.get_by_id(lid_safe)
            self.assertEqual(rec_after["status"], "unsubscribed_grace")
            self.assertEqual(rec_after["last_attempt_method"], "manual_browser")
            self.assertEqual(rec_after["attempt_count"], 1)

            ev_after = store.get_event(ev_id)
            ml_exec_after = ev_after["payload"]["ml_execution"]
            self.assertEqual(ml_exec_after["succeeded"], 1)
            self.assertEqual(ml_exec_after["failed"], 0)
            self.assertEqual(ml_exec_after["results"][0]["outcome"], "success")
        finally:
            server.stop()

        # Verifica rendering JS per 'ambiguous_needs_ai' (cliccabile) vs 'suspicious' (non cliccabile)
        node_exe = shutil.which("node") or workspace_paths.resolve_node_exe("node")
        if not node_exe:
            self.skipTest("node non disponibile per verifica JS")
        m_script = re.search(r"<script[^>]*>(.*)</script>", notifications_ui._HTML_PAGE, re.S)
        self.assertIsNotNone(m_script)
        js_src = m_script.group(1)
        m_fn = re.search(
            r"(function setMlDraftDecision\(.*?\nfunction renderMailingListDigestDetail\(ev\)\s*\{.*?\n\})",
            js_src,
            re.S,
        )
        self.assertIsNotNone(m_fn)
        with tempfile.TemporaryDirectory() as td:
            harness = (
                "const assert = require('assert');\n"
                "function esc(s) { return String(s ?? '').replace(/[&<>\"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c])); }\n"
                "function svgIcon() { return ''; }\n"
                "function apiUrl(p) { return '/' + p; }\n"
                "const mlDraftDecisions = {};\n"
                "const mlDraftCleanup = {};\n"
                + m_fn.group(1)
                + """
const evManual = {
  id: 99,
  title: 'Newsletter',
  payload: {
    signal: {
      metadata: {
        items: [
          {
            id: 3,
            sender_name: 'Bing',
            sender_email: 'bingwb@microsoft.com',
            last_subject: 'Report',
            seen_count: 1,
            safety_level: 'safe',
            unsubscribe_url: 'https://www.bing.com/webmasters/settings/communicationperf'
          },
          {
            id: 8,
            sender_name: 'Spam',
            sender_email: 'promo@spam-finto.xyz',
            last_subject: 'Click',
            seen_count: 1,
            safety_level: 'suspicious',
            unsubscribe_url: 'https://bit.ly/fake-unsub'
          }
        ]
      }
    },
    ml_execution: {
      status: 'completed',
      decisions: { '3': 'unsubscribe', '8': 'unsubscribe' },
      results: [
        { id: 3, outcome: 'ambiguous_needs_ai', detail: 'Pagina non riconosciuta.', url: 'https://www.bing.com/webmasters/settings/communicationperf' },
        { id: 8, outcome: 'ambiguous_needs_ai', detail: 'Sospetta', url: 'https://bit.ly/fake-unsub' }
      ]
    }
  }
};
const htmlOut = renderMailingListDigestDetail(evManual);
assert.ok(htmlOut.includes('openMailingListUnsubscribePage(event, 3,'), 'Verifica manuale deve aprire la pagina di disiscrizione');
assert.ok(htmlOut.includes('Apri pagina disiscrizione'), 'Deve mostrare pulsante Apri pagina disiscrizione');
assert.ok(htmlOut.includes('Segna come disiscritta'), 'Deve mostrare pulsante Segna come disiscritta');
assert.ok(!htmlOut.includes('openMailingListUnsubscribePage(event, 8,'), 'Link sospetto non deve essere cliccabile');
console.log('OK');
"""
            )
            harness_file = Path(td) / "test_ml_manual.js"
            harness_file.write_text(harness, encoding="utf-8")
            run_res = subprocess.run([str(node_exe), str(harness_file)], capture_output=True, text=True, timeout=15)
            self.assertEqual(run_res.returncode, 0, f"Test JS manual fallito:\n{run_res.stderr}\n{run_res.stdout}")
            self.assertIn("OK", run_res.stdout)

    def test_settings_bridge_manual_unsubscribe_actions(self) -> None:
        sig_safe = _build_eml_signal(
            sender="Bing <bingwb@microsoft.com>",
            headers={"List-Unsubscribe": "<https://www.bing.com/webmasters/settings/communicationperf>"},
        )
        lid_safe = int(mlm.ingest_signal(self.ur, sig_safe, skip_online=True)["record"]["id"])

        sig_susp = _build_eml_signal(
            sender="Promo <promo@spam-finto.xyz>",
            headers={
                "List-Unsubscribe": "<https://bit.ly/fake-unsub>",
                "Authentication-Results": "mx.test; spf=fail; dkim=fail",
            },
        )
        lid_susp = int(mlm.ingest_signal(self.ur, sig_susp, skip_online=True)["record"]["id"])

        r_open_ok = settings_bridge.action_manage_mailing_lists({
            "user_root": str(self.ur),
            "op": "open_unsubscribe_url",
            "id": lid_safe,
            "dry_run": True,
        })
        self.assertTrue(r_open_ok["ok"])
        self.assertEqual(r_open_ok["url"], "https://www.bing.com/webmasters/settings/communicationperf")

        r_open_susp = settings_bridge.action_manage_mailing_lists({
            "user_root": str(self.ur),
            "op": "open_unsubscribe_url",
            "id": lid_susp,
            "dry_run": True,
        })
        self.assertFalse(r_open_susp["ok"])

        r_mark = settings_bridge.action_manage_mailing_lists({
            "user_root": str(self.ur),
            "op": "mark_manual_unsubscribed",
            "id": lid_safe,
        })
        self.assertTrue(r_mark["ok"])
        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))
        rec_after = store.get_by_id(lid_safe)
        self.assertEqual(rec_after["status"], "unsubscribed_grace")
        self.assertEqual(rec_after["last_attempt_method"], "manual_browser")

    def test_deferred_status_excluded_from_digest_and_reopened_only_on_new_email(self) -> None:
        sig1 = _build_eml_signal(
            sender="News <news@wait-list.it>",
            subject="Edizione 1",
            headers={"List-Unsubscribe": "<https://wait-list.it/unsubscribe>"},
        )
        sig1.message_id = "<msg-1@wait-list.it>"
        sig1.uid = "101"

        res1 = mlm.ingest_signal(self.ur, sig1, skip_online=True)
        self.assertIsNotNone(res1)
        lid = int(res1["record"]["id"])
        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.ur))

        store.set_status(lid, "deferred", result_note="Rimandata dall'utente.")
        self.assertEqual(store.get_by_id(lid)["status"], "deferred")
        self.assertEqual(store.get_pending_for_digest(), [])
        self.assertEqual(store.get_stats()["deferred"], 1)

        # Stesso message_id / uid -> resta deferred
        res_same = mlm.ingest_signal(self.ur, sig1, skip_online=True)
        self.assertEqual(res_same["transition"], "kept_deferred")
        self.assertEqual(res_same["record"]["status"], "deferred")

        # Scansione retroattiva anche con nuovo messaggio -> resta deferred
        sig2 = _build_eml_signal(
            sender="News <news@wait-list.it>",
            subject="Edizione 2",
            headers={"List-Unsubscribe": "<https://wait-list.it/unsubscribe>"},
        )
        sig2.message_id = "<msg-2@wait-list.it>"
        sig2.uid = "102"
        res_retro = mlm.ingest_signal(self.ur, sig2, skip_online=True, retroactive_scan=True)
        self.assertEqual(res_retro["transition"], "kept_deferred")
        self.assertEqual(res_retro["record"]["status"], "deferred")

        # Nuova email reale -> riapre in pending_review e torna nel digest
        sig3 = _build_eml_signal(
            sender="News <news@wait-list.it>",
            subject="Edizione 3",
            headers={"List-Unsubscribe": "<https://wait-list.it/unsubscribe>"},
        )
        sig3.message_id = "<msg-3@wait-list.it>"
        sig3.uid = "103"
        res_new = mlm.ingest_signal(self.ur, sig3, skip_online=True)
        self.assertEqual(res_new["transition"], "reopened_from_deferred")
        self.assertEqual(res_new["record"]["status"], "pending_review")
        self.assertEqual(store.get_stats()["deferred"], 0)
        self.assertEqual([int(r["id"]) for r in store.get_pending_for_digest()], [lid])

    def test_notifications_ui_defer_radio_default_draft_and_badge(self) -> None:
        import re
        import shutil
        import subprocess
        import notifications_ui

        node_exe = shutil.which("node") or workspace_paths.resolve_node_exe("node")
        if not node_exe:
            self.skipTest("node non disponibile per verifica JS")

        m_script = re.search(r"<script[^>]*>(.*)</script>", notifications_ui._HTML_PAGE, re.S)
        self.assertIsNotNone(m_script)
        js_src = m_script.group(1)
        m_fn = re.search(
            r"(function setMlDraftDecision\(.*?\nfunction renderMailingListDigestDetail\(ev\)\s*\{.*?\n\})",
            js_src,
            re.S,
        )
        self.assertIsNotNone(m_fn)

        with tempfile.TemporaryDirectory() as td:
            harness = (
                "const assert = require('assert');\n"
                "function esc(s) { return String(s ?? '').replace(/[&<>\"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c])); }\n"
                "function svgIcon() { return ''; }\n"
                "function apiUrl(p) { return '/' + p; }\n"
                "const mlDraftDecisions = {};\n"
                "const mlDraftCleanup = {};\n"
                + m_fn.group(1)
                + """
const ev = {
  id: 55,
  title: 'Newsletter',
  payload: {
    signal: {
      metadata: {
        items: [
          { id: 1, sender_name: 'Safe', sender_email: 'a@safe.it', last_subject: 'S', seen_count: 1, safety_level: 'safe' },
          { id: 2, sender_name: 'Susp', sender_email: 'b@susp.xyz', last_subject: 'X', seen_count: 1, safety_level: 'suspicious' }
        ]
      }
    },
    ml_execution: null
  }
};
const initialHtml = renderMailingListDigestDetail(ev);
assert.ok(initialHtml.includes('value="defer"'), '4° radio defer deve essere presente');
assert.ok(initialHtml.includes('Nessuna azione'), 'etichetta Nessuna azione deve essere presente');
assert.ok(/name="ml_dec_55_1" value="unsubscribe"\\s+checked/.test(initialHtml), 'default safe deve restare unsubscribe');
assert.ok(/name="ml_dec_55_2" value="ignore_spam"\\s+checked/.test(initialHtml), 'default suspicious deve restare ignore_spam');

setMlDraftDecision(55, 1, 'defer');
const draftHtml = renderMailingListDigestDetail(ev);
assert.ok(/name="ml_dec_55_1" value="defer"\\s+checked/.test(draftHtml), 'defer deve restare checked in draft');

const lockedEv = JSON.parse(JSON.stringify(ev));
lockedEv.payload.ml_execution = { status: 'completed', decisions: { '1': 'defer', '2': 'ignore_spam' }, results: [] };
const lockedHtml = renderMailingListDigestDetail(lockedEv);
assert.ok(lockedHtml.includes('>Nessuna azione<'), 'con ml_execution completed e decision defer deve mostrare badge Nessuna azione');
assert.ok(/name="ml_dec_55_1" value="defer"\\s+checked/.test(lockedHtml), 'defer deve restare checked a stato bloccato');
console.log('OK');
"""
            )
            harness_file = Path(td) / "test_ml_defer.js"
            harness_file.write_text(harness, encoding="utf-8")
            run_res = subprocess.run([str(node_exe), str(harness_file)], capture_output=True, text=True, timeout=15)
            self.assertEqual(run_res.returncode, 0, f"Test JS defer fallito:\n{run_res.stderr}\n{run_res.stdout}")
            self.assertIn("OK", run_res.stdout)


if __name__ == "__main__":
    unittest.main()
