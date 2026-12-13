#!/usr/bin/env python3
"""Isolated unit tests for .agents/plugins/backoffice-suite/bin/settings_bridge.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BRIDGE_DIR = REPO_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin"
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import settings_bridge as sb  # noqa: E402


class TestSettingsBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user_root"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        self.ka_cfg = Path(self._tmp.name) / "keepalive_config.json"
        self.ka_state = Path(self._tmp.name) / "keepalive_state.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _base_payload(self, extra: dict | None = None) -> dict:
        p = {
            "user_root": str(self.user_root),
            "keepalive_config_path": str(self.ka_cfg),
            "keepalive_state_path": str(self.ka_state),
            "_skip_process_check": True,
        }
        if extra:
            p.update(extra)
        return p

    def test_load_all_and_watcher_settings_roundtrip(self) -> None:
        res = sb.action_load_all(self._base_payload())
        self.assertTrue(res["ok"])
        self.assertIn("watcher", res)
        self.assertIn("keepalive", res)
        self.assertIn("profile", res)
        self.assertIn("vault", res)
        # Keep-Alive non configurato -> mai falso positivo "enabled: True"
        self.assertFalse(res["keepalive"]["config_exists"])
        self.assertFalse(res["keepalive"]["config"]["enabled"])
        self.assertFalse(res["keepalive"]["effective_enabled"])

        w_res = sb.action_save_watcher(
            self._base_payload(
                {
                    "poll_interval_seconds": 600,
                    "quiet_hours": {"enabled": True, "start": "22:00", "end": "07:00"},
                    "doubtful_triage": {"enabled": True, "interval_minutes": 240},
                    "scadenziario": {"enabled": True, "sync_todo": True},
                    "proactive": {"preset": "full", "model": "pro"},
                    "interactive_model": "gemini-4-neon-high",
                }
            )
        )
        self.assertTrue(w_res["ok"])
        self.assertEqual(w_res["watcher"]["poll_interval_seconds"], 600)
        self.assertTrue(w_res["watcher"]["quiet_hours"]["enabled"])
        self.assertEqual(w_res["watcher"]["doubtful_triage"]["interval_minutes"], 240)
        self.assertTrue(w_res["watcher"]["scadenziario"]["enabled"])
        self.assertEqual(w_res["watcher"]["proactive"]["model"], "pro")
        reloaded = sb.action_load_all(self._base_payload())
        self.assertEqual(reloaded["watcher"]["interactive_model"], "gemini-4-neon-high")

    def test_presence_and_custom_rules_lifecycle(self) -> None:
        p_res = sb.action_set_presence(self._base_payload({"local_email_paused": True}))
        self.assertTrue(p_res["ok"])
        self.assertTrue(p_res["local_email_paused"])

        add_res = sb.action_manage_rule(
            self._base_payload(
                {
                    "op": "add",
                    "name": "Esami Sangue",
                    "user_intent": "Avvisami appena arriva il referto delle analisi del sangue.",
                    "keywords": "referto, analisi",
                    "exclude_keywords": "newsletter, coupon",
                    "mode": "one_shot",
                    "action": "notify_and_wakeup",
                }
            )
        )
        self.assertTrue(add_res["ok"])
        rid = add_res["rule_id"]

        tog_res = sb.action_manage_rule(self._base_payload({"op": "toggle", "rule_id": rid, "enabled": False}))
        self.assertTrue(tog_res["ok"])

        # Modifica regola esistente preservando rule_id e enabled=False
        upd_res = sb.action_manage_rule(
            self._base_payload(
                {
                    "op": "add",
                    "rule_id": rid,
                    "name": "Esami Sangue Aggiornato",
                    "user_intent": "Descrizione aggiornata per il triage AI.",
                    "keywords": "referto, emocromo",
                    "exclude_keywords": "promo",
                    "mode": "recurring",
                    "action": "notify_only",
                    "enabled": False,
                }
            )
        )
        self.assertTrue(upd_res["ok"])
        self.assertTrue(upd_res["updated"])
        loaded = sb.action_load_all(self._base_payload())
        custom_r = next(r for r in loaded["watcher"]["rules"] if r["id"] == rid)
        self.assertEqual(custom_r["user_intent"], "Descrizione aggiornata per il triage AI.")
        self.assertFalse(custom_r["enabled"])
        self.assertEqual(custom_r["match"].get("exclude_keywords"), ["promo"])

        # Errore pulito su rule_id inesistente
        bad_res = sb.action_manage_rule(self._base_payload({"op": "toggle", "rule_id": "non_esiste", "enabled": True}))
        self.assertFalse(bad_res["ok"])

        del_res = sb.action_manage_rule(self._base_payload({"op": "delete", "rule_id": rid}))
        self.assertTrue(del_res["ok"])

    def test_keepalive_save_and_telegram_users(self) -> None:
        ka_res = sb.action_save_keepalive(
            self._base_payload(
                {
                    "action": "save",
                    "enabled": False,
                    "adaptive_schedule": True,
                    "morning_interval_minutes": 180,
                    "afternoon_interval_minutes": 90,
                    "evening_interval_minutes": 60,
                    "eod_min_gap_minutes": 20,
                }
            )
        )
        self.assertTrue(ka_res["ok"])
        raw_bytes = self.ka_cfg.read_bytes()
        self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"))
        saved = json.loads(raw_bytes.decode("utf-8"))
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["evening_interval_minutes"], 60)

        u_add = sb.action_manage_telegram_user(
            self._base_payload(
                {"op": "add", "nome": "Mario", "cognome": "Rossi", "numero": "+39 333 1112233", "role": "tecnico"}
            )
        )
        self.assertTrue(u_add["ok"])

        u_role = sb.action_manage_telegram_user(
            self._base_payload({"op": "set_role", "numero": "3331112233", "role": "amministrazione"})
        )
        self.assertTrue(u_role["ok"])

        u_strict = sb.action_manage_telegram_user(self._base_payload({"op": "set_strict", "strict_mode": True}))
        self.assertTrue(u_strict["ok"])
        self.assertTrue(u_strict["strict_mode"])

        u_rem = sb.action_manage_telegram_user(self._base_payload({"op": "remove", "numero": "3331112233"}))
        self.assertTrue(u_rem["ok"])

    def test_profile_and_email_account_never_stores_password_in_profile(self) -> None:
        # P.IVA con checksum invalido deve essere respinta
        bad_pr = sb.action_save_profile(
            self._base_payload({"ragione_sociale": "Test", "partita_iva": "12345678901"})
        )
        self.assertFalse(bad_pr["ok"])

        pr = sb.action_save_profile(
            self._base_payload(
                {
                    "ragione_sociale": "Azienda Test Srl",
                    "partita_iva": "01212270324",
                    "codice_sdi": "ABC1234",
                    "iban": "IT60X0542811101000000123456",
                    "email_primaria": "info@test.it",
                    "crm": "HubSpot",
                    "work_dir": "D:/Documenti/TestWork",
                }
            )
        )
        self.assertTrue(pr["ok"])

        # Verifica local_machine.json salvato sotto paths.cartella_documenti_lavoro (NO root work_dir)
        lm = json.loads((self.user_root / "config" / "local_machine.json").read_text(encoding="utf-8"))
        self.assertEqual(lm["paths"]["cartella_documenti_lavoro"], "D:/Documenti/TestWork")
        self.assertNotIn("work_dir", lm)
        self.assertTrue((self.user_root / "config" / "PROFILO_AZIENDA.md").is_file())
        loaded_pr = sb.action_load_all(self._base_payload())["profile"]
        self.assertEqual(loaded_pr["work_dir"], "D:/Documenti/TestWork")
        self.assertEqual(loaded_pr["crm"], "HubSpot")

        em = sb.action_manage_email_account(
            self._base_payload(
                {
                    "op": "upsert",
                    "alias": "info_test",
                    "email": "info@test.it",
                    "provider": "netsons",
                    "imap_host": "mail.test.it",
                    "smtp_host": "mail.test.it",
                    "drafts_folder": "INBOX.Drafts",
                    "transport": "auto",
                    "is_default": True,
                }
            )
        )
        self.assertTrue(em["ok"])

        # Secondo upsert senza drafts_folder/transport deve preservarli!
        em2 = sb.action_manage_email_account(
            self._base_payload(
                {
                    "op": "upsert",
                    "alias": "info_test",
                    "email": "info@test.it",
                    "display_name": "Test Aggiornato",
                    "provider": "netsons",
                    "imap_host": "mail.test.it",
                    "smtp_host": "mail.test.it",
                    "is_default": True,
                }
            )
        )
        self.assertTrue(em2["ok"])
        accs = sb.action_load_all(self._base_payload())["email_accounts"]
        self.assertEqual(accs[0]["drafts_folder"], "INBOX.Drafts")
        self.assertEqual(accs[0]["transport"], "auto")

        prof_txt = (self.user_root / "config" / "profilo_azienda.json").read_text(encoding="utf-8")
        self.assertIn("Azienda Test Srl", prof_txt)
        self.assertIn("info_test", prof_txt)
        self.assertNotIn("password", prof_txt.lower())

        em_del = sb.action_manage_email_account(self._base_payload({"op": "delete", "alias": "info_test"}))
        self.assertTrue(em_del["ok"])

    def test_vault_status_masks_values(self) -> None:
        v = sb.action_vault_action(self._base_payload({"op": "status"}))
        self.assertTrue(v["ok"])
        self.assertIn("vault", v)
        for item in v["vault"].get("keys", []):
            masked = str(item.get("masked") or "")
            self.assertTrue("*" in masked or "..." in masked, f"Unexpected unmasked value: {masked}")
        # set_secret senza secrets.key deve ritornare ok=False pulito (no crash unhandled)
        no_key = sb.action_vault_action(
            self._base_payload({"op": "set_secret", "name": "TEST_KEY", "value": "dummy_val"})
        )
        self.assertFalse(no_key["ok"])
        self.assertIn("error", no_key)

    def test_save_and_load_toast_snooze_minutes(self) -> None:
        r_save = sb.action_save_watcher(
            self._base_payload({"proactive": {"toast_snooze_minutes": 20}})
        )
        self.assertTrue(r_save["ok"])
        self.assertEqual(r_save["watcher"]["proactive"]["toast_snooze_minutes"], 20)
        loaded = sb.action_load_all(self._base_payload())
        self.assertEqual(loaded["watcher"]["proactive"]["toast_snooze_minutes"], 20)

    def test_shift_relay_presets_save_cleanup_and_stop(self) -> None:
        from unittest import mock

        loaded = sb.action_load_all(self._base_payload())
        self.assertIn("shift_relay", loaded)
        sr = loaded["shift_relay"]
        self.assertEqual(sr["preset"], "08_23")
        self.assertEqual(sr["slot_hours"], "8,12,16,20,23")
        self.assertIn("--slot-hours 8,12,16,20,23", sr["prompt_template"])
        self.assertIn("SHIFT_QUOTA_EXHAUSTED", sr["prompt_template"])

        # Salva fascia alternativa 08_22 e verifica persistenza in profilo_azienda.json
        r_sched = sb.action_shift_relay(
            self._base_payload({"action": "save_schedule", "preset": "08_22"})
        )
        self.assertTrue(r_sched["ok"])
        self.assertEqual(r_sched["slot_hours"], "8,12,16,20,22")
        reloaded = sb.action_load_all(self._base_payload())
        self.assertEqual(reloaded["shift_relay"]["preset"], "08_22")
        self.assertEqual(reloaded["shift_relay"]["slot_hours"], "8,12,16,20,22")
        self.assertIn("--slot-hours 8,12,16,20,22", reloaded["shift_relay"]["prompt_template"])

        # Cleanup legacy keepalive -> enabled=False
        self.ka_cfg.write_text(json.dumps({"enabled": True}), encoding="utf-8")
        r_clean = sb.action_shift_relay(self._base_payload({"action": "cleanup_legacy"}))
        self.assertTrue(r_clean["ok"])
        self.assertFalse(json.loads(self.ka_cfg.read_text(encoding="utf-8"))["enabled"])

        # request_stop con mock email_tool (attivo -> invia handoff ttl=60; inattivo -> already_stopped)
        fake_et = mock.MagicMock()
        fake_et.bridge_presence_status.return_value = {"ok": True, "kv_configured": True, "active": True}
        fake_et.bridge_presence_heartbeat.return_value = {"ok": True, "kv_configured": True}
        with mock.patch.object(sb, "_load_email_tool_module", return_value=fake_et):
            r_stop = sb.action_shift_relay(self._base_payload({"action": "request_stop"}))
        self.assertTrue(r_stop["ok"])
        self.assertTrue(r_stop["stop_requested"])
        fake_et.bridge_presence_heartbeat.assert_called_once()
        call_kwargs = fake_et.bridge_presence_heartbeat.call_args.kwargs
        self.assertEqual(call_kwargs["owner"], "tg_shift_handoff")
        self.assertEqual(call_kwargs["ttl_sec"], 60)

        fake_et2 = mock.MagicMock()
        fake_et2.bridge_presence_status.return_value = {"ok": True, "kv_configured": True, "active": False}
        with mock.patch.object(sb, "_load_email_tool_module", return_value=fake_et2):
            r_stop2 = sb.action_shift_relay(self._base_payload({"action": "request_stop"}))
        self.assertTrue(r_stop2["ok"])
        self.assertTrue(r_stop2["already_stopped"])
        fake_et2.bridge_presence_heartbeat.assert_not_called()


if __name__ == "__main__":
    unittest.main()
