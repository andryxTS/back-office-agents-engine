#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test automatizzati per l'integrazione profilo utente di tools/android_bridge.py.
Tutti i test usano mock di ADB/subprocess: zero dipendenza da smartphone fisico.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import android_bridge as ab  # noqa: E402

TEMPLATE_PATH = ENGINE_ROOT / "config" / "profilo_azienda.template.json"
SCHEMA_PATH = ENGINE_ROOT / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda" / "config_schema.json"


def _run_cli(argv: list[str]) -> tuple[int, dict]:
    buf = io.StringIO()
    exit_code = 0
    with mock.patch.object(sys, "argv", ["android_bridge.py"] + argv), redirect_stdout(buf):
        try:
            ab.main()
        except SystemExit as exc:
            exit_code = int(exc.code) if isinstance(exc.code, int) else 1
    out_text = buf.getvalue().strip()
    return exit_code, json.loads(out_text) if out_text else {}


class TestAndroidBridgeProfile(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="android_profile_test_")
        self.user_root = Path(self.tmp_dir.name)
        self.cfg_dir = self.user_root / "config"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        self.prof_path = self.cfg_dir / "profilo_azienda.json"
        self.md_path = self.cfg_dir / "PROFILO_AZIENDA.md"
        shutil.copy2(TEMPLATE_PATH, self.prof_path)
        self.fake_cache = self.user_root / "android_last.json"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_01_profile_status_unconfigured_no_adb_call(self):
        with mock.patch.object(ab, "find_adb", side_effect=AssertionError("ADB non deve essere chiamato!")):
            code, data = _run_cli(["profile-status", "--user-root", str(self.user_root), "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertFalse(data["configured"])
        self.assertIn("onboarding_hint", data)

    def test_02_enable_tcpip_registers_profile_and_status_is_idempotent(self):
        fake_adb = Path("adb_mock.exe")

        def fake_adb_run(_adb, args, timeout=20, binary=False):
            if args == ["devices", "-l"]:
                return mock.Mock(returncode=0, stdout="List of devices attached\nR58XUSB123 device\n", stderr="")
            if args[:3] == ["-s", "R58XUSB123", "tcpip"]:
                return mock.Mock(returncode=0, stdout="restarting in TCP mode port: 5555\n", stderr="")
            if args == ["connect", "10.166.217.192:5555"]:
                return mock.Mock(returncode=0, stdout="connected to 10.166.217.192:5555\n", stderr="")
            raise AssertionError(f"Unexpected adb_run args: {args}")

        def fake_shell(_adb, _serial, cmd, timeout=20):
            if "getprop ro.product.manufacturer" in cmd:
                return (
                    "MFG=samsung\n"
                    "MODEL=SM-A256B\n"
                    "ANDROID=16\n"
                    "PATCH=2026-08-05\n"
                    "WAKE=Dozing\n"
                    "FOCUS=mCurrentFocus=Window{123}\n"
                )
            if "dumpsys battery" in cmd:
                return "  level: 85\n  status: 3\n  temperature: 230\n"
            if "ip -4 addr" in cmd:
                return "    inet 10.166.217.192/24\n"
            return ""

        with (
            mock.patch.object(ab, "STATE_CACHE_FILE", self.fake_cache),
            mock.patch.object(ab, "find_adb", return_value=fake_adb),
            mock.patch.object(ab, "detect_wifi_gateway", return_value="10.166.217.192"),
            mock.patch.object(ab, "adb_run", side_effect=fake_adb_run),
            mock.patch.object(ab, "shell_cmd", side_effect=fake_shell),
            mock.patch.object(ab.time, "sleep", return_value=None),
        ):
            code, data = _run_cli(["enable-tcpip", "--user-root", str(self.user_root), "--json"])

        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertTrue(data["wireless_connected"])
        self.assertTrue(data["profile_sync"]["synced"])
        self.assertEqual(data["profile_sync"]["action"], "added")

        saved = json.loads(self.prof_path.read_text(encoding="utf-8"))
        dev = saved["archivi_e_integrazioni"]["smartphone_android"]
        self.assertEqual(dev["brand"], "samsung")
        self.assertEqual(dev["model"], "SM-A256B")
        self.assertEqual(dev["android_version"], "16")
        self.assertEqual(dev["usb_serial"], "R58XUSB123")
        self.assertEqual(dev["connection_mode"], "hotspot_tcpip")
        self.assertEqual(dev["last_endpoint"], "10.166.217.192:5555")
        self.assertTrue(dev["is_samsung"])
        self.assertEqual(dev["tool_hint"], ab.DEFAULT_ANDROID_TOOL_HINT)
        self.assertEqual(dev["skill_ref"], ab.DEFAULT_ANDROID_SKILL_REF)
        init_ts = dev["initialized_at"]

        # Validazione JSON Schema Draft 7 e zero path Windows
        try:
            import jsonschema
            schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
            jsonschema.validate(instance=saved, schema=schema)
        except ImportError:
            pass
        md_text = self.md_path.read_text(encoding="utf-8")
        self.assertIn("SM-A256B", md_text)
        self.assertIn("10.166.217.192:5555", md_text)
        self.assertIsNone(re.search(r"(?<!file:///)(?<![A-Za-z0-9_])[A-Za-z]:[/\\]", md_text))

        # Status successivo con stessi parametri: unchanged=True, zero overwrite
        def fake_adb_wireless(_adb, args, timeout=20, binary=False):
            if args == ["devices", "-l"]:
                return mock.Mock(returncode=0, stdout="List of devices attached\n10.166.217.192:5555 device\n", stderr="")
            raise AssertionError(f"Unexpected adb_run args: {args}")

        mtime_before = self.prof_path.stat().st_mtime_ns
        with (
            mock.patch.object(ab, "STATE_CACHE_FILE", self.fake_cache),
            mock.patch.object(ab, "find_adb", return_value=fake_adb),
            mock.patch.object(ab, "detect_wifi_gateway", return_value="10.166.217.192"),
            mock.patch.object(ab, "adb_run", side_effect=fake_adb_wireless),
            mock.patch.object(ab, "shell_cmd", side_effect=fake_shell),
        ):
            code2, data2 = _run_cli(["status", "--user-root", str(self.user_root), "--json"])

        self.assertEqual(code2, 0)
        self.assertFalse(data2["profile_sync"]["synced"])
        self.assertTrue(data2["profile_sync"]["unchanged"])
        self.assertEqual(self.prof_path.stat().st_mtime_ns, mtime_before)

        # Status con IP cambiato: aggiorna last_endpoint preservando usb_serial e initialized_at
        def fake_adb_new_ip(_adb, args, timeout=20, binary=False):
            if args == ["devices", "-l"]:
                return mock.Mock(returncode=0, stdout="List of devices attached\n192.168.1.44:5555 device\n", stderr="")
            raise AssertionError(f"Unexpected adb_run args: {args}")

        with (
            mock.patch.object(ab, "STATE_CACHE_FILE", self.fake_cache),
            mock.patch.object(ab, "find_adb", return_value=fake_adb),
            mock.patch.object(ab, "detect_wifi_gateway", return_value="192.168.1.1"),
            mock.patch.object(ab, "adb_run", side_effect=fake_adb_new_ip),
            mock.patch.object(ab, "shell_cmd", side_effect=fake_shell),
        ):
            code3, data3 = _run_cli(["status", "--user-root", str(self.user_root), "--json"])

        self.assertEqual(code3, 0)
        self.assertTrue(data3["profile_sync"]["synced"])
        self.assertEqual(data3["profile_sync"]["action"], "updated")
        saved3 = json.loads(self.prof_path.read_text(encoding="utf-8"))
        dev3 = saved3["archivi_e_integrazioni"]["smartphone_android"]
        self.assertEqual(dev3["last_endpoint"], "192.168.1.44:5555")
        self.assertEqual(dev3["connection_mode"], "wifi_tcpip")
        self.assertEqual(dev3["usb_serial"], "R58XUSB123")
        self.assertEqual(dev3["initialized_at"], init_ts)

        # profile-status restituisce configured=True senza chiamare ADB
        with mock.patch.object(ab, "find_adb", side_effect=AssertionError("ADB non deve essere chiamato!")):
            code4, data4 = _run_cli(["profile-status", "--user-root", str(self.user_root), "--json"])
        self.assertEqual(code4, 0)
        self.assertTrue(data4["configured"])
        self.assertEqual(data4["smartphone_android"]["last_endpoint"], "192.168.1.44:5555")

    def test_03_resolve_device_uses_profile_endpoint_without_temp_cache(self):
        saved = json.loads(self.prof_path.read_text(encoding="utf-8"))
        saved["archivi_e_integrazioni"]["smartphone_android"] = {
            "stato": "CONFIGURATO",
            "brand": "samsung",
            "model": "SM-A256B",
            "transport": "wireless",
            "connection_mode": "hotspot_tcpip",
            "tcpip_port": 5555,
            "last_endpoint": "10.20.30.40:5555",
        }
        self.prof_path.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")

        connected_once = {"done": False}
        tried: list[str] = []

        def fake_adb_run(_adb, args, timeout=20, binary=False):
            if args == ["devices", "-l"]:
                if connected_once["done"]:
                    return mock.Mock(returncode=0, stdout="List of devices attached\n10.20.30.40:5555 device\n", stderr="")
                return mock.Mock(returncode=0, stdout="List of devices attached\n", stderr="")
            if args[0] == "connect":
                tried.append(args[1])
                if args[1] == "10.20.30.40:5555":
                    connected_once["done"] = True
                    return mock.Mock(returncode=0, stdout="connected to 10.20.30.40:5555\n", stderr="")
                return mock.Mock(returncode=1, stdout="", stderr="failed")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch.object(ab, "STATE_CACHE_FILE", self.user_root / "missing_cache.json"),
            mock.patch.object(ab, "detect_wifi_gateway", return_value="192.168.1.1"),
            mock.patch.object(ab, "adb_run", side_effect=fake_adb_run),
        ):
            serial, transport, err, _hint = ab.resolve_device(Path("adb_mock.exe"), user_root=self.user_root)

        self.assertEqual(err, "")
        self.assertEqual(serial, "10.20.30.40:5555")
        self.assertEqual(transport, "wireless")
        self.assertEqual(tried[0], "10.20.30.40:5555")

    def test_04_profile_forget_removes_section_and_cache(self):
        saved = json.loads(self.prof_path.read_text(encoding="utf-8"))
        saved["archivi_e_integrazioni"]["smartphone_android"] = {
            "stato": "CONFIGURATO",
            "brand": "samsung",
            "model": "SM-A256B",
            "transport": "wireless",
            "connection_mode": "hotspot_tcpip",
            "tcpip_port": 5555,
            "last_endpoint": "10.20.30.40:5555",
        }
        self.prof_path.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
        self.fake_cache.write_text('{"last_endpoint":"10.20.30.40:5555"}', encoding="utf-8")

        with mock.patch.object(ab, "STATE_CACHE_FILE", self.fake_cache):
            code, data = _run_cli(["profile-forget", "--user-root", str(self.user_root), "--json"])

        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertTrue(data["removed"])
        self.assertTrue(data["cache_cleared"])
        self.assertFalse(self.fake_cache.exists())
        after = json.loads(self.prof_path.read_text(encoding="utf-8"))
        self.assertNotIn("smartphone_android", after["archivi_e_integrazioni"])
        self.assertNotIn("Smartphone Android Collegato", self.md_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
