import ctypes
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import chrome_backoffice  # noqa: E402


class TestChromeBackOffice(unittest.TestCase):
    def test_build_chrome_flags_modes(self) -> None:
        f_hidden = chrome_backoffice.build_chrome_flags(9223, "C:/tmp/prof", "hidden", "https://keep.google.com/")
        self.assertIn("--window-position=-32000,-32000", f_hidden)
        self.assertIn("--mute-audio", f_hidden)
        self.assertNotIn("--headless=new", f_hidden)
        self.assertIn("https://keep.google.com/", f_hidden)

        f_hidden_audio = chrome_backoffice.build_chrome_flags(
            9223, "C:/tmp/prof", "hidden", "https://www.instagram.com/", mute_audio=False
        )
        self.assertIn("--window-position=-32000,-32000", f_hidden_audio)
        self.assertNotIn("--mute-audio", f_hidden_audio)

        f_min = chrome_backoffice.build_chrome_flags(9223, "C:/tmp/prof", "minimized")
        self.assertIn("--window-position=-32000,-32000", f_min)
        self.assertIn("--mute-audio", f_min)

        f_vis = chrome_backoffice.build_chrome_flags(9223, "C:/tmp/prof", "visible")
        self.assertNotIn("--window-position=-32000,-32000", f_vis)
        self.assertNotIn("--headless=new", f_vis)
        self.assertNotIn("--mute-audio", f_vis)

        f_vis_muted = chrome_backoffice.build_chrome_flags(9223, "C:/tmp/prof", "visible", mute_audio=True)
        self.assertIn("--mute-audio", f_vis_muted)

        f_hl = chrome_backoffice.build_chrome_flags(9223, "C:/tmp/prof", "headless")
        self.assertIn("--headless=new", f_hl)
        self.assertIn("--mute-audio", f_hl)

    def test_is_rect_offscreen(self) -> None:
        fake_u32 = MagicMock()
        fake_u32.MonitorFromRect.return_value = 1

        self.assertTrue(chrome_backoffice._is_rect_offscreen((-32000, -32000, -30080, -30968), user32=fake_u32))
        self.assertTrue(chrome_backoffice._is_rect_offscreen((100, 100, 250, 500), user32=fake_u32))
        self.assertTrue(chrome_backoffice._is_rect_offscreen((100, 100, 800, 250), user32=fake_u32))
        self.assertFalse(chrome_backoffice._is_rect_offscreen((100, 100, 900, 700), user32=fake_u32))

        fake_u32.MonitorFromRect.return_value = 0
        self.assertTrue(chrome_backoffice._is_rect_offscreen((100, 100, 900, 700), user32=fake_u32))

    def test_sanitize_profile_window_placement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            def_dir = Path(tmp) / "Default"
            def_dir.mkdir(parents=True, exist_ok=True)
            prefs_path = def_dir / "Preferences"
            prefs_path.write_text(
                json.dumps(
                    {
                        "browser": {
                            "window_placement": {
                                "bottom": -30968,
                                "left": -32000,
                                "maximized": False,
                                "right": -30080,
                                "top": -32000,
                                "work_area_bottom": 1032,
                                "work_area_left": 0,
                                "work_area_right": 1920,
                                "work_area_top": 0,
                            }
                        },
                        "profile": {"name": "BackOffice"},
                    }
                ),
                encoding="utf-8",
            )

            changed = chrome_backoffice.sanitize_profile_window_placement(
                tmp, target_rect=(100, 100, 1380, 900)
            )
            self.assertTrue(changed)

            updated = json.loads(prefs_path.read_text(encoding="utf-8"))
            wp = updated["browser"]["window_placement"]
            self.assertEqual((wp["left"], wp["top"], wp["right"], wp["bottom"]), (100, 100, 1380, 900))
            self.assertEqual(updated["profile"]["name"], "BackOffice")

            changed_again = chrome_backoffice.sanitize_profile_window_placement(tmp)
            self.assertFalse(changed_again)

    @unittest.skipUnless(sys.platform == "win32", "Richiede Win32 ctypes")
    def test_apply_win32_hide_sets_toolwindow_and_only_if_offscreen(self) -> None:
        fake_u32 = MagicMock()
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        get_attr = "GetWindowLongPtrW" if is_64 else "GetWindowLongW"
        set_attr = "SetWindowLongPtrW" if is_64 else "SetWindowLongW"
        setattr(fake_u32, get_attr, MagicMock(return_value=chrome_backoffice.WS_EX_APPWINDOW))
        setattr(fake_u32, set_attr, MagicMock(return_value=chrome_backoffice.WS_EX_APPWINDOW))
        fake_u32.MonitorFromRect.return_value = 1
        fake_u32.IsWindowVisible.return_value = 1

        def _rect_onscreen(_hwnd, rect_ptr):
            rect = ctypes.cast(rect_ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = 100, 100, 1100, 800
            return 1

        def _rect_offscreen(_hwnd, rect_ptr):
            rect = ctypes.cast(rect_ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = -32000, -32000, -30080, -30968
            return 1

        with patch.object(ctypes.windll, "user32", fake_u32), patch.object(
            chrome_backoffice, "stop_flash"
        ) as m_stop:
            fake_u32.GetWindowRect.side_effect = _rect_onscreen
            skipped = chrome_backoffice._apply_win32_hide([555], only_if_offscreen=True)
            self.assertEqual(skipped, 0)
            fake_u32.ShowWindow.assert_not_called()

            fake_u32.GetWindowRect.side_effect = _rect_offscreen
            hid = chrome_backoffice._apply_win32_hide([555], only_if_offscreen=True)
            self.assertEqual(hid, 1)
            set_fn = getattr(fake_u32, set_attr)
            new_ex = set_fn.call_args[0][2]
            self.assertTrue(new_ex & chrome_backoffice.WS_EX_TOOLWINDOW)
            self.assertTrue(new_ex & chrome_backoffice.WS_EX_NOACTIVATE)
            self.assertFalse(new_ex & chrome_backoffice.WS_EX_APPWINDOW)
            self.assertGreaterEqual(m_stop.call_count, 2)

    @unittest.skipUnless(sys.platform == "win32", "Richiede Win32 ctypes")
    def test_apply_win32_show_restores_appwindow_and_offscreen_rect(self) -> None:
        fake_u32 = MagicMock()
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        get_attr = "GetWindowLongPtrW" if is_64 else "GetWindowLongW"
        set_attr = "SetWindowLongPtrW" if is_64 else "SetWindowLongW"
        setattr(
            fake_u32,
            get_attr,
            MagicMock(return_value=chrome_backoffice.WS_EX_TOOLWINDOW | chrome_backoffice.WS_EX_NOACTIVATE),
        )
        setattr(fake_u32, set_attr, MagicMock(return_value=0))
        fake_u32.MonitorFromRect.return_value = 1

        def _get_wp(_hwnd, wp_ptr):
            wp = ctypes.cast(wp_ptr, ctypes.POINTER(chrome_backoffice.WINDOWPLACEMENT)).contents
            wp.rcNormalPosition.left = -32000
            wp.rcNormalPosition.top = -32000
            wp.rcNormalPosition.right = -30080
            wp.rcNormalPosition.bottom = -30968
            return 1

        def _get_rect(_hwnd, rect_ptr):
            rect = ctypes.cast(rect_ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = -32000, -32000, -30080, -30968
            return 1

        fake_u32.GetWindowPlacement.side_effect = _get_wp
        fake_u32.GetWindowRect.side_effect = _get_rect

        smart_mock = {
            "rect": (120, 80, 1400, 960),
            "work_area": (0, 0, 1920, 1040),
            "monitor_area": (0, 0, 1920, 1080),
        }

        with patch.object(ctypes.windll, "user32", fake_u32), patch.object(
            chrome_backoffice, "stop_flash"
        ) as m_stop, patch.object(
            chrome_backoffice, "compute_smart_target_rect", return_value=smart_mock
        ):
            shown = chrome_backoffice._apply_win32_show([777])
            self.assertEqual(shown, 1)
            set_fn = getattr(fake_u32, set_attr)
            restored_ex = set_fn.call_args[0][2]
            self.assertTrue(restored_ex & chrome_backoffice.WS_EX_APPWINDOW)
            self.assertFalse(restored_ex & chrome_backoffice.WS_EX_TOOLWINDOW)
            self.assertFalse(restored_ex & chrome_backoffice.WS_EX_NOACTIVATE)
            fake_u32.SetWindowPlacement.assert_called_once()
            fake_u32.SetForegroundWindow.assert_called_once_with(777)
            self.assertGreaterEqual(m_stop.call_count, 2)

    def test_cdp_find_matching_tab_exact_prefix_root_and_no_false_deep_path(self) -> None:
        tabs = [
            {"id": "T_KEEP", "type": "page", "url": "https://keep.google.com/#home"},
            {"id": "T_GH", "type": "page", "url": "https://github.com/settings/profile"},
            {"id": "T_IFR", "type": "iframe", "url": "https://github.com/settings/codespaces"},
        ]
        with patch.object(chrome_backoffice, "cdp_get_json", return_value=tabs):
            m_exact = chrome_backoffice.cdp_find_matching_tab(9223, "https://github.com/settings/profile/")
            self.assertEqual(m_exact["id"], "T_GH")

            m_prefix = chrome_backoffice.cdp_find_matching_tab(9223, "https://github.com/settings")
            self.assertEqual(m_prefix["id"], "T_GH")

            m_root = chrome_backoffice.cdp_find_matching_tab(9223, "https://keep.google.com/")
            self.assertEqual(m_root["id"], "T_KEEP")

            m_host_only = chrome_backoffice.cdp_find_matching_tab(9223, "github.com")
            self.assertEqual(m_host_only["id"], "T_GH")

            # Deep-path diverso dello stesso host NON deve matchare T_GH
            m_other = chrome_backoffice.cdp_find_matching_tab(9223, "https://github.com/settings/keys")
            self.assertIsNone(m_other)

            # Prefisso parziale di segmento ("prof") NON deve matchare "profile"
            m_partial_seg = chrome_backoffice.cdp_find_matching_tab(9223, "https://github.com/settings/prof")
            self.assertIsNone(m_partial_seg)

    def test_cmd_show_activates_matching_tab_before_show_without_new_tab(self) -> None:
        parser = chrome_backoffice.build_parser()
        args = parser.parse_args(["show", "--foreground", "--dock", "--port", "9223", "--url", "https://github.com/settings/codespaces"])
        call_order = []

        def _fake_activate(port, tid, timeout=2.0):
            call_order.append(("activate", port, tid))
            return True

        def _fake_show(hwnds, exclude_pids=None):
            call_order.append(("show", hwnds))
            return 1

        with patch.object(
            chrome_backoffice,
            "cdp_find_matching_tab",
            return_value={"id": "T_CS", "type": "page", "url": "https://github.com/settings/codespaces"},
        ), patch.object(chrome_backoffice, "cdp_activate_target", side_effect=_fake_activate), patch.object(
            chrome_backoffice, "cdp_open_url"
        ) as m_open, patch.object(
            chrome_backoffice, "get_chrome_pids_for_port", return_value=[1234]
        ), patch.object(
            chrome_backoffice, "find_windows_for_pids", return_value=[9999]
        ), patch.object(
            chrome_backoffice, "_apply_win32_show", side_effect=_fake_show
        ), patch.object(
            chrome_backoffice, "_trigger_dock_best_effort", return_value=False
        ) as m_dock:
            rc = chrome_backoffice.cmd_show(args)
            self.assertEqual(rc, 0)
            m_open.assert_not_called()
            m_dock.assert_called_once()
            self.assertEqual(call_order, [("activate", 9223, "T_CS"), ("show", [9999])])

        # Anche --target-id deve attivare direttamente senza aprire nuove tab
        args_tid = parser.parse_args(["show", "--foreground", "--dock", "--port", "9223", "--target-id", "T_DIRECT"])
        call_order.clear()
        with patch.object(chrome_backoffice, "cdp_activate_target", side_effect=_fake_activate), patch.object(
            chrome_backoffice, "cdp_open_url"
        ) as m_open, patch.object(
            chrome_backoffice, "get_chrome_pids_for_port", return_value=[1234]
        ), patch.object(
            chrome_backoffice, "find_windows_for_pids", return_value=[9999]
        ), patch.object(
            chrome_backoffice, "_apply_win32_show", side_effect=_fake_show
        ), patch.object(
            chrome_backoffice, "_trigger_dock_best_effort", return_value=False
        ) as m_dock:
            rc = chrome_backoffice.cmd_show(args_tid)
            self.assertEqual(rc, 0)
            m_open.assert_not_called()
            m_dock.assert_called_once()
            self.assertEqual(call_order, [("activate", 9223, "T_DIRECT"), ("show", [9999])])

    def test_trigger_dock_suppressed_under_unittest_and_env(self) -> None:
        with patch.object(chrome_backoffice.subprocess, "Popen") as m_popen:
            # 1. Di default sotto unittest, _trigger_dock_best_effort deve essere soppresso
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("BACKOFFICE_ALLOW_DOCK_IN_TESTS", None)
                os.environ.pop("BACKOFFICE_DISABLE_DOCK_TRIGGER", None)
                self.assertFalse(chrome_backoffice._trigger_dock_best_effort())
                m_popen.assert_not_called()

            # 2. Con BACKOFFICE_DISABLE_DOCK_TRIGGER=1 resta soppresso anche se ALLOW=1
            with patch.dict(
                os.environ,
                {"BACKOFFICE_ALLOW_DOCK_IN_TESTS": "1", "BACKOFFICE_DISABLE_DOCK_TRIGGER": "1"},
                clear=False,
            ):
                self.assertFalse(chrome_backoffice._trigger_dock_best_effort())
                m_popen.assert_not_called()

            # 3. Con opt-in esplicito in test (e Popen mockato), avvia il subprocess
            with patch.dict(
                os.environ,
                {"BACKOFFICE_ALLOW_DOCK_IN_TESTS": "1", "BACKOFFICE_DISABLE_DOCK_TRIGGER": "0"},
                clear=False,
            ), patch.object(Path, "is_file", return_value=True):
                self.assertTrue(chrome_backoffice._trigger_dock_best_effort())
                m_popen.assert_called_once()

    def test_cmd_start_defaults_to_hidden_and_respects_minimized(self) -> None:
        parser = chrome_backoffice.build_parser()
        args_default = parser.parse_args(["start", "--port", "9223"])
        args_min = parser.parse_args(["start", "--port", "9223", "--minimized"])

        with patch.object(chrome_backoffice, "cancel_idle_timer"), patch.object(
            chrome_backoffice, "cdp_get_json", return_value={"Browser": "Chrome/Test", "webSocketDebuggerUrl": "ws://test"}
        ), patch.object(chrome_backoffice, "get_chrome_pids_for_port", return_value=[]), patch.object(
            chrome_backoffice, "print_json"
        ) as m_print:
            rc_def = chrome_backoffice.cmd_start(args_default)
            self.assertEqual(rc_def, 0)
            self.assertEqual(m_print.call_args[0][0]["mode"], "hidden")

            rc_min = chrome_backoffice.cmd_start(args_min)
            self.assertEqual(rc_min, 0)
            self.assertEqual(m_print.call_args[0][0]["mode"], "minimized")

    def test_cmd_show_opens_new_window_when_tray_only_zero_windows(self) -> None:
        parser = chrome_backoffice.build_parser()
        args = parser.parse_args(["show", "--foreground", "--port", "9223"])
        expected_profile = os.path.abspath(args.profile_dir)

        with patch.object(chrome_backoffice, "cancel_idle_timer"), patch.object(
            chrome_backoffice, "cdp_get_json", return_value={"Browser": "Chrome/159.0"}
        ), patch.object(
            chrome_backoffice, "get_chrome_pids_for_port", return_value=[1624]
        ), patch.object(
            chrome_backoffice, "find_windows_for_pids", return_value=[]
        ), patch.object(
            chrome_backoffice, "_run_interactive_win32_op", return_value=0
        ), patch.object(
            chrome_backoffice, "_open_new_window_for_existing_instance", return_value=(True, 1)
        ) as m_open_win, patch.object(
            chrome_backoffice, "_trigger_dock_best_effort", return_value=False
        ), patch.object(
            chrome_backoffice, "print_json"
        ) as m_print:
            rc = chrome_backoffice.cmd_show(args)
            self.assertEqual(rc, 0)
            m_open_win.assert_called_once_with(port=9223, profile_dir=expected_profile, url=None)
            payload = m_print.call_args[0][0]
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["windows_restored"], 1)
            self.assertTrue(payload["new_window_launched"])
            self.assertTrue(payload["foreground"])
            self.assertFalse(payload["dock_triggered"])

    def test_cmd_show_defaults_to_zero_focus_taskbar_with_flash_no_dock(self) -> None:
        parser = chrome_backoffice.build_parser()
        args = parser.parse_args(["show", "--port", "9223", "--target-id", "T_IG"])
        self.assertFalse(args.foreground)
        self.assertFalse(args.dock)
        self.assertTrue(args.flash)

        with patch.object(chrome_backoffice, "cancel_idle_timer"), patch.object(
            chrome_backoffice, "cdp_get_json", return_value={"Browser": "Chrome/159.0"}
        ), patch.object(chrome_backoffice, "cdp_activate_target", return_value=True), patch.object(
            chrome_backoffice, "get_chrome_pids_for_port", return_value=[1234]
        ), patch.object(
            chrome_backoffice, "find_windows_for_pids", return_value=[9999]
        ), patch.object(
            chrome_backoffice,
            "compute_smart_target_rect",
            return_value={"rect": (0, 0, 1280, 720), "work_area": (0, 0, 1280, 720), "monitor_area": (0, 0, 1280, 720)},
        ), patch.object(
            chrome_backoffice, "_apply_win32_minimize_quiet", return_value=1
        ) as m_min, patch.object(
            chrome_backoffice, "_apply_win32_show"
        ) as m_show, patch.object(
            chrome_backoffice, "_trigger_dock_best_effort"
        ) as m_dock, patch.object(
            chrome_backoffice, "print_json"
        ) as m_print:
            rc = chrome_backoffice.cmd_show(args)
            self.assertEqual(rc, 0)
            m_show.assert_not_called()
            m_dock.assert_not_called()
            m_min.assert_called_once()
            self.assertTrue(m_min.call_args.kwargs.get("flash"))
            payload = m_print.call_args[0][0]
            self.assertFalse(payload["foreground"])
            self.assertTrue(payload["no_focus"])
            self.assertTrue(payload["flashed"])
            self.assertFalse(payload["dock_triggered"])

    def test_cmd_hide_if_not_foreground(self) -> None:
        parser = chrome_backoffice.build_parser()
        args = parser.parse_args(["hide", "--if-not-foreground", "--port", "9223"])
        self.assertTrue(args.if_not_foreground)

        with patch.object(chrome_backoffice, "is_cdp_headless", return_value=False), patch.object(
            chrome_backoffice, "get_chrome_pids_for_port", return_value=[1234]
        ), patch.object(
            chrome_backoffice, "find_windows_for_pids", return_value=[9999]
        ), patch.object(
            chrome_backoffice, "_apply_win32_hide", return_value=1
        ) as m_hide, patch.object(
            chrome_backoffice, "print_json"
        ) as m_print:
            rc = chrome_backoffice.cmd_hide(args)
            self.assertEqual(rc, 0)
            m_hide.assert_called_once_with([9999], only_if_offscreen=False, only_if_not_foreground=True)
            payload = m_print.call_args[0][0]
            self.assertTrue(payload["only_if_not_foreground"])

    def test_cmd_start_no_mute_audio_swaps_muted_instance(self) -> None:
        parser = chrome_backoffice.build_parser()
        args = parser.parse_args(["start", "--hidden", "--no-mute-audio", "--port", "9223"])
        cdp_responses = [
            {"Browser": "Chrome/159.0", "webSocketDebuggerUrl": "ws://old"},
            {"Browser": "Chrome/159.0", "webSocketDebuggerUrl": "ws://new"},
        ]
        with patch.object(chrome_backoffice, "cancel_idle_timer"), patch.object(
            chrome_backoffice, "cdp_get_json", side_effect=cdp_responses
        ), patch.object(
            chrome_backoffice, "is_cdp_headless", return_value=False
        ), patch.object(
            chrome_backoffice, "is_cdp_muted", return_value=True
        ), patch.object(
            chrome_backoffice, "_stop_chrome_instance"
        ) as m_stop, patch.object(
            chrome_backoffice, "find_chrome_executable", return_value=r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        ), patch.object(
            chrome_backoffice, "ensure_profile_defaults"
        ), patch.object(
            chrome_backoffice, "sanitize_profile_window_placement"
        ), patch.object(
            chrome_backoffice, "launch_chrome_detached", return_value=4321
        ) as m_launch, patch.object(
            chrome_backoffice, "get_chrome_pids_for_port", return_value=[4321]
        ), patch.object(
            chrome_backoffice, "_write_runtime_mode"
        ) as m_write_rt, patch.object(
            chrome_backoffice, "_is_recent_hidden_ok", return_value=True
        ), patch.object(
            chrome_backoffice, "print_json"
        ) as m_print:
            rc = chrome_backoffice.cmd_start(args)
            self.assertEqual(rc, 0)
            m_stop.assert_called_once()
            self.assertFalse(m_launch.call_args.kwargs["mute_audio"])
            self.assertFalse(m_write_rt.call_args.kwargs["muted"])
            payload = m_print.call_args[0][0]
            self.assertTrue(payload["swapped_for_audio"])
            self.assertFalse(payload["muted"])

    def test_cmd_status_exposes_muted(self) -> None:
        parser = chrome_backoffice.build_parser()
        args = parser.parse_args(["status", "--port", "9223"])
        with patch.object(
            chrome_backoffice, "get_idle_timer_status", return_value={"armed": False}
        ), patch.object(
            chrome_backoffice,
            "cdp_get_json",
            side_effect=[{"Browser": "Chrome/159.0", "webSocketDebuggerUrl": "ws://ok"}, []],
        ), patch.object(
            chrome_backoffice, "is_cdp_headless", return_value=False
        ), patch.object(
            chrome_backoffice, "is_cdp_muted", return_value=False
        ), patch.object(
            chrome_backoffice, "print_json"
        ) as m_print:
            rc = chrome_backoffice.cmd_status(args)
            self.assertEqual(rc, 0)
            payload = m_print.call_args[0][0]
            self.assertTrue(payload["running"])
            self.assertFalse(payload["muted"])

    def test_cmd_create_shortcut_audio_default_and_override(self) -> None:
        parser = chrome_backoffice.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            fake_lnk = Path(tmp) / "Chrome Back-Office.lnk"
            def _fake_ps(*_a, **_kw):
                fake_lnk.write_bytes(b"lnk")
                return MagicMock(returncode=0, stdout="", stderr="")

            with patch.object(
                chrome_backoffice, "find_chrome_executable", return_value=r"C:\Chrome\chrome.exe"
            ), patch.object(
                chrome_backoffice, "cdp_get_json", return_value={"Browser": "Chrome/159.0"}
            ), patch.object(
                chrome_backoffice.subprocess, "run", side_effect=_fake_ps
            ), patch.object(
                chrome_backoffice, "print_json"
            ) as m_print:
                args_def = parser.parse_args(["create-shortcut", "--dest", tmp])
                self.assertEqual(chrome_backoffice.cmd_create_shortcut(args_def), 0)
                self.assertNotIn("--mute-audio", m_print.call_args[0][0]["arguments"])

                args_mute = parser.parse_args(["create-shortcut", "--dest", tmp, "--mute-audio"])
                self.assertEqual(chrome_backoffice.cmd_create_shortcut(args_mute), 0)
                self.assertIn("--mute-audio", m_print.call_args[0][0]["arguments"])


if __name__ == "__main__":
    unittest.main()
