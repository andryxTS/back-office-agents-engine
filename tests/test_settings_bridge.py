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
        self.assertEqual(sr["preset"], "08_2015")
        self.assertEqual(sr["slot_hours"], "8,12,16,20,20:15")
        self.assertEqual(sr["daily_end_time"], "20:15")
        self.assertIn("--slot-hours 8,12,16,20,20:15", sr["prompt_template"])
        self.assertIn("SHIFT_QUOTA_EXHAUSTED", sr["prompt_template"])

        # Salva fascia alternativa 08_20 e verifica persistenza in profilo_azienda.json
        r_sched = sb.action_shift_relay(
            self._base_payload({"action": "save_schedule", "preset": "08_20"})
        )
        self.assertTrue(r_sched["ok"])
        self.assertEqual(r_sched["slot_hours"], "8,12,16,20")
        self.assertEqual(r_sched["daily_end_time"], "20:00")
        reloaded = sb.action_load_all(self._base_payload())
        self.assertEqual(reloaded["shift_relay"]["preset"], "08_20")
        self.assertEqual(reloaded["shift_relay"]["slot_hours"], "8,12,16,20")
        self.assertEqual(reloaded["shift_relay"]["daily_end_time"], "20:00")
        self.assertIn("--slot-hours 8,12,16,20", reloaded["shift_relay"]["prompt_template"])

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

    def test_installer_export_maintainer_gate_and_copy(self) -> None:
        from unittest import mock

        # 1. Non-maintainer: hidden in load_all and blocked in action_installer_export
        with mock.patch.object(sb, "_is_maintainer_environment", return_value=False):
            loaded_client = sb.action_load_all(self._base_payload())
            self.assertFalse(loaded_client["is_maintainer"])
            self.assertIsNone(loaded_client["installer_export"])
            blocked = sb.action_installer_export(self._base_payload({"op": "status"}))
            self.assertFalse(blocked["ok"])
            self.assertIn("Manutentore", blocked["error"])
            blocked_via_load = sb.action_load_all(
                self._base_payload({"_action": "installer_export", "op": "status"})
            )
            self.assertFalse(blocked_via_load["ok"])

        # 2. Maintainer: visible in load_all with valid inventory and _action dispatch
        loaded_mnt = sb.action_load_all(self._base_payload())
        self.assertTrue(loaded_mnt["is_maintainer"])
        ie = loaded_mnt["installer_export"]
        self.assertIsInstance(ie, dict)
        self.assertTrue(ie["inventory"]["core_ready"])
        self.assertEqual(ie["inventory"]["packages_total_slots"], len(sb._INSTALLER_PKG_SLOTS))

        via_load = sb.action_load_all(
            self._base_payload({"_action": "installer_export", "op": "status"})
        )
        self.assertTrue(via_load["ok"])
        self.assertTrue(via_load["installer_export"]["inventory"]["core_ready"])

        # 3. Copy core-only with create_subfolder=True
        dest_root = Path(self._tmp.name) / "usb_sim"
        dest_root.mkdir(parents=True, exist_ok=True)
        r_copy = sb.action_installer_export(
            self._base_payload(
                {
                    "op": "copy",
                    "destination": str(dest_root),
                    "include_packages": False,
                    "create_subfolder": True,
                }
            )
        )
        self.assertTrue(r_copy["ok"], r_copy.get("error"))
        target_dir = Path(r_copy["target_dir"])
        self.assertEqual(target_dir, dest_root / "BackOffice_Installer")
        self.assertTrue((target_dir / "Installa_BackOffice.cmd").is_file())
        self.assertTrue((target_dir / "installer" / "setup_wizard.ps1").is_file())
        self.assertTrue((target_dir / "installer" / "ui" / "index.html").is_file())
        pkg_dir = target_dir / "installer" / "packages"
        if pkg_dir.exists():
            copied_slots = {p.name for p in pkg_dir.iterdir()}
            self.assertLessEqual(copied_slots, {"node_portable"})

        # 4. Anti-double-nesting when destination is already BackOffice_Installer
        r_copy_nested = sb.action_installer_export(
            self._base_payload(
                {
                    "op": "copy",
                    "destination": str(target_dir),
                    "include_packages": False,
                    "create_subfolder": True,
                }
            )
        )
        self.assertTrue(r_copy_nested["ok"])
        self.assertEqual(Path(r_copy_nested["target_dir"]), target_dir)
        self.assertFalse((target_dir / "BackOffice_Installer").exists())

        # 5. Incremental skip on synthetic packages directory
        fake_pkg_file = Path(self._tmp.name) / "fake_pkg.exe"
        fake_pkg_file.write_bytes(b"MZ" + b"0" * 1024)
        fake_pkg_items = [(fake_pkg_file, Path("installer") / "packages" / "git" / "fake_pkg.exe")]
        with mock.patch.object(sb, "_iter_installer_package_files", return_value=fake_pkg_items):
            r_pkg1 = sb.action_installer_export(
                self._base_payload(
                    {
                        "op": "copy",
                        "destination": str(dest_root),
                        "include_packages": True,
                        "create_subfolder": True,
                    }
                )
            )
            self.assertTrue(r_pkg1["ok"], r_pkg1.get("error"))
            self.assertEqual(r_pkg1["skipped_count"], 0)
            self.assertTrue((target_dir / "installer" / "packages" / "git" / "fake_pkg.exe").is_file())

            # Second copy: unchanged package file must be skipped
            r_pkg2 = sb.action_installer_export(
                self._base_payload(
                    {
                        "op": "copy",
                        "destination": str(dest_root),
                        "include_packages": True,
                        "create_subfolder": True,
                    }
                )
            )
            self.assertTrue(r_pkg2["ok"], r_pkg2.get("error"))
            self.assertEqual(r_pkg2["skipped_count"], 1)

        # 6. Anti-self-copy guard into ENGINE_ROOT
        r_self = sb.action_installer_export(
            self._base_payload(
                {
                    "op": "copy",
                    "destination": str(sb.ENGINE_ROOT),
                    "include_packages": False,
                    "create_subfolder": False,
                }
            )
        )
        self.assertFalse(r_self["ok"])
        self.assertIn("sorgente", r_self["error"])

        # 7. Maintainer save_drop_key + auto-bundling optimizer_seed.json
        test_key = "dk_test_1234567890abcdef"
        r_save_dk = sb.action_installer_export(
            self._base_payload({"op": "save_drop_key", "drop_key": test_key})
        )
        self.assertTrue(r_save_dk["ok"], r_save_dk.get("error"))
        self.assertTrue(r_save_dk["installer_export"]["optimizer_drop_key"]["configured"])
        self.assertEqual(r_save_dk["installer_export"]["optimizer_drop_key"]["value"], test_key)

        r_copy_dk = sb.action_installer_export(
            self._base_payload(
                {
                    "op": "copy",
                    "destination": str(dest_root),
                    "include_packages": False,
                    "create_subfolder": True,
                    "include_drop_key": True,
                }
            )
        )
        self.assertTrue(r_copy_dk["ok"], r_copy_dk.get("error"))
        self.assertTrue(r_copy_dk["drop_key_bundled"])
        seed_file = target_dir / "installer" / "optimizer_seed.json"
        self.assertTrue(seed_file.is_file())
        seed_json = json.loads(seed_file.read_text(encoding="utf-8"))
        self.assertEqual(seed_json["drop_key"], test_key)

        # Toggle off removes stale seed file on destination
        r_copy_nodk = sb.action_installer_export(
            self._base_payload(
                {
                    "op": "copy",
                    "destination": str(dest_root),
                    "include_packages": False,
                    "create_subfolder": True,
                    "include_drop_key": False,
                }
            )
        )
        self.assertTrue(r_copy_nodk["ok"], r_copy_nodk.get("error"))
        self.assertFalse(r_copy_nodk["drop_key_bundled"])
        self.assertFalse(seed_file.exists())

    def test_settings_ui_no_dangling_loginreq_reference(self):
        plugin_root = sb.ENGINE_ROOT / ".agents" / "plugins" / "backoffice-suite"
        src_js = (plugin_root / "src" / "settings.js").read_text(encoding="utf-8")
        dist_html = (plugin_root / "dist" / "settings.html").read_text(encoding="utf-8")
        self.assertNotIn("loginReq", src_js)
        self.assertNotIn("loginReq", dist_html)
        self.assertGreater(len(dist_html), 50000)

    def test_remote_support_status_probe_offline_warning(self):
        from unittest import mock

        offline_st = {
            "running": True,
            "active": True,
            "status": "connected",
            "connectionState": "offline",
            "consecutiveErrors": 2,
            "lastPollOkAt": None,
            "lastPollError": "Connessione Internet assente o server di assistenza non raggiungibile. Verifica il Wi-Fi.",
            "relayReachable": False,
            "code": "ABC-123",
            "mode": "full",
            "commandCount": 0,
            "events": [],
        }
        with mock.patch.object(sb, "_get_remote_support_status", return_value=offline_st) as m_get:
            res = sb.action_remote_support({"op": "status", "probe": True})
            m_get.assert_called_once_with(probe=True)
            self.assertTrue(res["ok"])
            self.assertIn("warning", res)
            self.assertIn("Wi-Fi", res["warning"])
            self.assertEqual(res["remote_support"]["connectionState"], "offline")

    def test_communication_style_load_and_save_via_profile(self):
        agents_path = self.user_root / "AGENTS.md"
        agents_path.write_text(
            "# CONTESTO UTENTE\n\n## Profilo Aziendale & Dati Locali\n- Demo\n",
            encoding="utf-8",
        )
        # Stato iniziale default
        loaded0 = sb.action_load_all(self._base_payload())
        self.assertTrue(loaded0["ok"])
        self.assertIn("communication_style", loaded0)
        self.assertEqual(loaded0["communication_style"]["register"], "default")
        self.assertEqual(loaded0["communication_style"]["title"], "")
        self.assertEqual(loaded0["profile"]["comm_register"], "default")

        # Salvataggio rapido solo stile comunicazione (senza toccare profilo_azienda.json)
        prof_path = self.user_root / "config" / "profilo_azienda.json"
        self.assertFalse(prof_path.exists())
        r_set = sb.action_save_profile(
            self._base_payload(
                {
                    "_only_communication_style": True,
                    "comm_register": "lei",
                    "comm_title": "Ingegnere",
                }
            )
        )
        self.assertTrue(r_set["ok"], r_set.get("error"))
        self.assertFalse(prof_path.exists())
        self.assertEqual(r_set["communication_style"]["status"], "applied")

        loaded1 = sb.action_load_all(self._base_payload())
        self.assertEqual(loaded1["communication_style"]["register"], "lei")
        self.assertEqual(loaded1["communication_style"]["title"], "Ingegnere")
        self.assertEqual(loaded1["profile"]["comm_register"], "lei")
        self.assertEqual(loaded1["profile"]["comm_title"], "Ingegnere")

        # Salvataggio profilo completo aggiorna anche stile comunicazione
        r_full = sb.action_save_profile(
            self._base_payload(
                {
                    "ragione_sociale": "Studio Test S.r.l.",
                    "comm_register": "default",
                    "comm_title": "",
                }
            )
        )
        self.assertTrue(r_full["ok"], r_full.get("error"))
        self.assertTrue(prof_path.exists())
        self.assertEqual(r_full["communication_style"]["status"], "removed")
        self.assertNotIn("BACKOFFICE-COMMUNICATION-STYLE", agents_path.read_text(encoding="utf-8"))

    def test_second_pc_kit_visible_for_client_and_export(self) -> None:
        from unittest import mock
        # Prepare mock user credentials and oauth files in isolated temp dirs
        cfg_dir = self.user_root / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (self.user_root / ".backoffice-user.json").write_text(
            '{"profile": "elisa"}\n', encoding="utf-8"
        )
        (cfg_dir / "secrets.key").write_text("dummy-secret-key-12345\n", encoding="utf-8")
        (cfg_dir / "profilo_azienda.json").write_text(
            '{"azienda": {"ragione_sociale": "Elisa Studio"}}\n', encoding="utf-8"
        )
        oauth_dir = self.user_root.parent / "fake_oauth"
        oauth_dir.mkdir(parents=True, exist_ok=True)
        (oauth_dir / "client_secret.json").write_text('{"web":{}}\n', encoding="utf-8")
        (oauth_dir / "token.json").write_text('{"refresh_token":"rt"}\n', encoding="utf-8")

        fake_home = self.user_root.parent / "fake_home"
        ssh_dir = fake_home / ".ssh"
        ssh_dir.mkdir(parents=True, exist_ok=True)
        (ssh_dir / "backoffice_user_elisa_ed25519").write_text("PRIV\n", encoding="utf-8")
        (ssh_dir / "backoffice_user_elisa_ed25519.pub").write_text("PUB\n", encoding="utf-8")

        export_dest = self.user_root.parent / "usb_dest"
        export_dest.mkdir(parents=True, exist_ok=True)

        with (
            mock.patch.object(sb, "_is_maintainer_environment", return_value=False),
            mock.patch.object(sb, "_get_oauth_dir", return_value=oauth_dir),
            mock.patch.object(sb.Path, "home", return_value=fake_home),
            mock.patch.object(
                sb,
                "_read_git_origin_info",
                return_value=("git@github-backoffice-elisa:elisa/back-office-utente-elisa.git", "elisa", "back-office-utente-elisa"),
            ),
        ):
            # 1. Client sees second_pc_kit while installer_export stays hidden
            loaded = sb.action_load_all(self._base_payload())
            self.assertTrue(loaded["ok"])
            self.assertFalse(loaded["is_maintainer"])
            self.assertIsNone(loaded["installer_export"])
            self.assertIsNotNone(loaded["second_pc_kit"])
            inv = loaded["second_pc_kit"]["inventory"]
            self.assertEqual(inv["slug"], "elisa")
            self.assertEqual(inv["client_label"], "Elisa Studio")
            self.assertTrue(inv["has_secrets_key"])
            self.assertEqual(inv["oauth_count"], 2)
            self.assertTrue(inv["has_ssh_key"])

            # 2. Export creates BackOffice_Installer/second_pc_bundle with manifest and files
            r_exp = sb.action_second_pc_kit(
                self._base_payload(
                    {
                        "op": "export",
                        "destination": str(export_dest),
                        "sync_git_first": False,
                        "include_ssh_key": True,
                        "include_installer_core": False,
                        "create_subfolder": True,
                    }
                )
            )
            self.assertTrue(r_exp["ok"], r_exp.get("error"))
            bundle = export_dest / "BackOffice_Installer" / "second_pc_bundle"
            self.assertTrue((bundle / "second_pc_manifest.json").is_file())
            self.assertTrue((bundle / "secrets.key").is_file())
            self.assertTrue((bundle / "oauth" / "client_secret.json").is_file())
            self.assertTrue((bundle / "oauth" / "token.json").is_file())
            self.assertTrue((bundle / "ssh" / "backoffice_user_elisa_ed25519").is_file())
            self.assertTrue((bundle / "LEGGIMI_SECONDO_PC.txt").is_file())
            # No fallback snapshot needed when remote + ssh + sync skipped OK
            self.assertFalse((bundle / "user_repo_snapshot").exists())

            # 3. Export without SSH creates fallback user_repo_snapshot excluding secrets.key
            r_snap = sb.action_second_pc_kit(
                self._base_payload(
                    {
                        "op": "export",
                        "destination": str(export_dest),
                        "sync_git_first": False,
                        "include_ssh_key": False,
                        "include_installer_core": False,
                        "create_subfolder": True,
                    }
                )
            )
            self.assertTrue(r_snap["ok"], r_snap.get("error"))
            self.assertTrue((bundle / "user_repo_snapshot" / "config" / "profilo_azienda.json").is_file())
            self.assertFalse((bundle / "user_repo_snapshot" / "config" / "secrets.key").exists())

            # 4. Anti-self-copy rejects exporting into user_root or ENGINE_ROOT
            r_self_user = sb.action_second_pc_kit(
                self._base_payload(
                    {"op": "export", "destination": str(self.user_root), "create_subfolder": False}
                )
            )
            self.assertFalse(r_self_user["ok"])

            # 5. Via action_load_all dispatch
            r_via = sb.action_load_all(self._base_payload({"_action": "second_pc_kit", "op": "status"}))
            self.assertTrue(r_via["ok"])
            self.assertIn("second_pc_kit", r_via)


if __name__ == "__main__":
    unittest.main()
