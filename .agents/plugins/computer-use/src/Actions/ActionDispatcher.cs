// ============================================================================
// Module 6/9: Actions/ActionDispatcher.cs
// HandleAction, HandleBatch, UIA/MSAA Patterns, Safe Drafts Guardrail & Auto-Escalation
// ============================================================================
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

using Windows.Foundation;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;
using Windows.Storage.Streams;

namespace Antigravity.ComputerUse
{
    internal sealed partial class WorkerEngine
    {
        private static readonly string[] CriticalDestructivePatterns = new string[]
        {
            "conferma pagamento",
            "invia a sdi",
            "trasmetti a sdi",
            "elimina definitivamente",
            "cancella definitivamente",
            "invia bonifico",
            "esegui bonifico",
            "dispone bonifico",
            "autorizza pagamento",
            "trasmetti fattura",
            "paga ora",
            "formatta disco"
        };

        private static bool IsCriticalDestructiveTarget(string targetLabel)
        {
            if (string.IsNullOrWhiteSpace(targetLabel)) return false;
            string low = targetLabel.Trim().ToLowerInvariant();
            for (int i = 0; i < CriticalDestructivePatterns.Length; i++)
            {
                if (low.IndexOf(CriticalDestructivePatterns[i], StringComparison.Ordinal) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private FocusTelemetryState CaptureFastBatchStepState()
        {
            FocusTelemetryState st = new FocusTelemetryState();
            st.ForegroundHwnd = NativeMethods.GetForegroundWindow();
            st.ForegroundSummary = "";
            st.TargetZOrder = 0;
            return st;
        }

        private bool ExecuteControlledForegroundFallback(
            IntPtr targetWindowHwnd,
            IntPtr el,
            string action,
            string valueStr,
            bool pressEnter,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            out string methodUsed,
            out string reasonUsed)
        {
            methodUsed = "None";
            reasonUsed = GetStringParam(p, "reason", "UIA_PATTERN_UNAVAILABLE");
            if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd))
            {
                return false;
            }

            PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(targetWindowHwnd, p);
            if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
            {
                if (before != null) before.FocusStolenForced = false;
                return false;
            }

            bool resultOk = false;
            bool guardFailed = false;
            IDisposable lockScope = null;
            bool ownsScope = (_physicalScopeDepth == 0);
            if (ownsScope)
            {
                lockScope = InputLockGuard.EnterScope(4500);
            }
            else
            {
                TrackPhysicalTargetWindow(_outerPhysicalSnapshot, targetWindowHwnd, physSnap.WasIconic);
                HeartbeatPhysicalScope(4500);
            }
            _physicalScopeDepth++;
            try
            {
                AcquireForegroundReliable(targetWindowHwnd);

                if (before != null)
                {
                    before.FocusStolenForced = true;
                    before.Reason = reasonUsed;
                }

                if (action == "set_value" || action == "type_text" || action == "send_keys_post")
                {
                    if (el != IntPtr.Zero)
                    {
                        NativeMethods.RECT rcClick = UiaCom.GetElementBounds(el);
                        if (rcClick.Right > rcClick.Left && rcClick.Bottom > rcClick.Top)
                        {
                            int elCx = (rcClick.Left + rcClick.Right) / 2;
                            int elCy = (rcClick.Top + rcClick.Bottom) / 2;
                            string fgDiag;
                            string hitDiag;
                            if (!VerifyPreSendInputGuard(targetWindowHwnd, true, elCx, elCy, out fgDiag, out hitDiag))
                            {
                                guardFailed = true;
                            }
                            else
                            {
                                ExecutePhysicalMouseClick(elCx, elCy, "left");
                                Thread.Sleep(20);
                            }
                        }
                    }
                    string kbdFgDiag;
                    string kbdHitDiag;
                    if (!guardFailed && !VerifyPreSendInputGuard(targetWindowHwnd, false, 0, 0, out kbdFgDiag, out kbdHitDiag))
                    {
                        guardFailed = true;
                    }
                    if (!guardFailed)
                    {
                        bool fgClearFirst = GetBoolParam(p, "clear_first", action == "set_value");
                        if (fgClearFirst && el != IntPtr.Zero)
                        {
                            SendPhysicalCtrlABack();
                        }
                        ArrayList keysList = AsArrayList(p != null && p.ContainsKey("keys") ? p["keys"] : null);
                        bool parseTokens = GetBoolParam(p, "parse_tokens", GetBoolParam(p, "parse_special_keys", false));
                        int keyIntervalMs = Math.Max(0, Math.Min(2000, GetIntParam(p, "key_interval_ms", 15)));
                        bool hasEsc = ContainsPhysicalEscToken(valueStr, keysList, parseTokens) ||
                                      (!string.IsNullOrEmpty(valueStr) && valueStr.IndexOf("{ESC", StringComparison.OrdinalIgnoreCase) >= 0);
                        if (hasEsc) SetSuppressionEscHook(true);
                        try
                        {
                            if (!string.IsNullOrEmpty(valueStr))
                            {
                                ExecutePhysicalTextWithOptionalTokens(valueStr, parseTokens, false);
                            }
                            int dummySent = 0;
                            if (keysList != null && keysList.Count > 0)
                            {
                                ExecutePhysicalKeyList(keysList, keyIntervalMs, out dummySent);
                            }
                            if (pressEnter)
                            {
                                SendPhysicalVirtualKey(NativeMethods.VK_RETURN, false);
                            }
                        }
                        finally
                        {
                            if (hasEsc)
                            {
                                Thread.Sleep(25);
                                SetSuppressionEscHook(false);
                            }
                        }
                        methodUsed = "ForegroundFallback_SendInput_Keyboard";
                        resultOk = true;
                    }
                }
                else
                {
                    int clickX = 0;
                    int clickY = 0;
                    bool hasPoint = false;
                    if (el != IntPtr.Zero)
                    {
                        NativeMethods.RECT rc = UiaCom.GetElementBounds(el);
                        if (rc.Right > rc.Left && rc.Bottom > rc.Top)
                        {
                            int elCt = UiaCom.GetElementControlType(el);
                            clickX = (elCt == 50031) ? ComputeSplitButtonPrimaryX(rc) : ((rc.Left + rc.Right) / 2);
                            clickY = (rc.Top + rc.Bottom) / 2;
                            hasPoint = true;
                        }
                    }
                    if (!hasPoint && p != null)
                    {
                        bool hasWinXY = p.ContainsKey("x") && p.ContainsKey("y") && p["x"] != null && p["y"] != null;
                        bool hasScrXY = p.ContainsKey("screen_x") && p.ContainsKey("screen_y") && p["screen_x"] != null && p["screen_y"] != null;
                        if (hasWinXY || hasScrXY)
                        {
                            bool isScreen = GetBoolParam(p, "is_screen_coords", false) || (!hasWinXY && hasScrXY);
                            int rawX = (isScreen && hasScrXY) ? GetIntParam(p, "screen_x", 0) : GetIntParam(p, "x", 0);
                            int rawY = (isScreen && hasScrXY) ? GetIntParam(p, "screen_y", 0) : GetIntParam(p, "y", 0);
                            NativeMethods.RECT wrc;
                            NativeMethods.GetWindowRect(targetWindowHwnd, out wrc);
                            clickX = isScreen ? rawX : (wrc.Left + rawX);
                            clickY = isScreen ? rawY : (wrc.Top + rawY);
                            hasPoint = true;
                        }
                    }
                    if (hasPoint)
                    {
                        string fgDiag;
                        string hitDiag;
                        if (!VerifyPreSendInputGuard(targetWindowHwnd, true, clickX, clickY, out fgDiag, out hitDiag))
                        {
                            guardFailed = true;
                        }
                        else
                        {
                            string btn = (action == "right_click_at" || action == "right_click")
                                ? "right"
                                : ((action == "middle_click_at" || action == "middle_click")
                                    ? "middle"
                                    : ((action == "double_click_at" || action == "double_click") ? "double" : "left"));
                            ExecutePhysicalMouseClick(clickX, clickY, btn);
                            methodUsed = "ForegroundFallback_SendInput_Mouse";
                            resultOk = true;
                        }
                    }
                }
            }
            finally
            {
                _physicalScopeDepth--;
                if (ownsScope)
                {
                    ReleaseAllHeldPhysicalInputs();
                    RestorePhysicalSnapshot(physSnap);
                    if (lockScope != null)
                    {
                        try { lockScope.Dispose(); } catch { }
                    }
                }
            }

            if (guardFailed)
            {
                methodUsed = "FOREGROUND_OR_HITTEST_FAILED";
                if (before != null) before.FocusStolenForced = false;
                return false;
            }
            return resultOk;
        }

        private static void NormalizeActionParams(Dictionary<string, object> p)
        {
            if (p == null) return;

            if (!p.ContainsKey("action") || p["action"] == null || p["action"].ToString().Trim().Length == 0)
            {
                string aliasOp = "";
                if (p.ContainsKey("op") && p["op"] != null)
                {
                    aliasOp = p["op"].ToString().Trim();
                }
                if (aliasOp.Length == 0 && p.ContainsKey("type") && p["type"] != null)
                {
                    aliasOp = p["type"].ToString().Trim();
                }
                if (aliasOp.Length > 0)
                {
                    p["action"] = aliasOp;
                }
            }

            if (p.ContainsKey("action") && p["action"] != null)
            {
                string actRaw = p["action"].ToString().Trim().ToLowerInvariant();
                bool isAtomicPhys = GetBoolParam(p, "atomic_physical", false);
                if ((actRaw == "physical_drag" || actRaw == "cu_physical_drag") && !p.ContainsKey("use_physical_drag"))
                {
                    p["use_physical_drag"] = true;
                }
                else if (isAtomicPhys &&
                         (actRaw == "drag" || actRaw == "drag_and_drop" || actRaw == "stroke") &&
                         !p.ContainsKey("use_physical_drag"))
                {
                    p["use_physical_drag"] = true;
                }
                else if ((actRaw == "physical_scroll" || actRaw == "cu_physical_scroll") && !p.ContainsKey("force_foreground_fallback"))
                {
                    p["force_foreground_fallback"] = true;
                }
                else if (isAtomicPhys &&
                         (actRaw == "click" || actRaw == "click_at" ||
                          actRaw == "double_click" || actRaw == "double_click_at" ||
                          actRaw == "right_click" || actRaw == "right_click_at" ||
                          actRaw == "middle_click" || actRaw == "middle_click_at" ||
                          actRaw == "mouse_wheel" || actRaw == "wheel" || actRaw == "scroll_wheel") &&
                         !p.ContainsKey("force_foreground_fallback"))
                {
                    p["force_foreground_fallback"] = true;
                }
            }

            if ((!p.ContainsKey("target") || p["target"] == null) && p.ContainsKey("shell_target") && p["shell_target"] != null)
            {
                p["target"] = p["shell_target"];
            }

            if ((!p.ContainsKey("repeat") || p["repeat"] == null) && p.ContainsKey("count") && p["count"] != null)
            {
                p["repeat"] = p["count"];
            }

            GetStepOrReqRefId(p);

            if ((!p.ContainsKey("value") || p["value"] == null) && p.ContainsKey("text") && p["text"] != null)
            {
                p["value"] = p["text"];
            }
            else if ((!p.ContainsKey("text") || p["text"] == null) && p.ContainsKey("value") && p["value"] != null)
            {
                p["text"] = p["value"];
            }

            if ((!p.ContainsKey("target_name_contains") || p["target_name_contains"] == null) &&
                p.ContainsKey("name_contains") && p["name_contains"] != null)
            {
                p["target_name_contains"] = p["name_contains"];
            }

            if ((!p.ContainsKey("to_x") || p["to_x"] == null) && p.ContainsKey("x2") && p["x2"] != null)
            {
                p["to_x"] = p["x2"];
            }
            if ((!p.ContainsKey("to_y") || p["to_y"] == null) && p.ContainsKey("y2") && p["y2"] != null)
            {
                p["to_y"] = p["y2"];
            }

            bool hasFg = p.ContainsKey("allow_foreground_fallback") && p["allow_foreground_fallback"] != null;
            bool hasPhys = p.ContainsKey("allow_physical_fallback") && p["allow_physical_fallback"] != null;
            if (hasPhys && !hasFg)
            {
                p["allow_foreground_fallback"] = p["allow_physical_fallback"];
            }
            else if (hasFg && !hasPhys)
            {
                p["allow_physical_fallback"] = p["allow_foreground_fallback"];
            }

            if ((!p.ContainsKey("coord_mode") || p["coord_mode"] == null || p["coord_mode"].ToString().Trim().Length == 0) &&
                p.ContainsKey("coord_space") && p["coord_space"] != null)
            {
                string csRaw = p["coord_space"].ToString().Trim().ToLowerInvariant();
                if (csRaw == "screen" || csRaw == "absolute" || csRaw == "desktop")
                {
                    p["coord_mode"] = "screen";
                    if (!p.ContainsKey("is_screen_coords") || p["is_screen_coords"] == null)
                    {
                        p["is_screen_coords"] = true;
                    }
                }
                else if (csRaw == "window" || csRaw == "relative" || csRaw == "client")
                {
                    p["coord_mode"] = "window";
                    if (!p.ContainsKey("is_screen_coords") || p["is_screen_coords"] == null)
                    {
                        p["is_screen_coords"] = false;
                    }
                }
            }

            if ((!p.ContainsKey("is_screen_coords") || p["is_screen_coords"] == null) &&
                p.ContainsKey("coord_mode") && p["coord_mode"] != null)
            {
                string cmRaw = p["coord_mode"].ToString().Trim().ToLowerInvariant();
                if (cmRaw == "screen" || cmRaw == "absolute" || cmRaw == "desktop")
                {
                    p["is_screen_coords"] = true;
                }
                else if (cmRaw == "window" || cmRaw == "relative" || cmRaw == "client")
                {
                    p["is_screen_coords"] = false;
                }
            }
        }

        private static string NormalizeActionName(string rawAction, bool hasSelectors, bool hasAnyCoords)
        {
            string raw = (rawAction ?? "").Trim().ToLowerInvariant();
            if (raw.Length == 0) raw = "invoke";

            if (raw == "close" || raw == "close_window" || raw == "close_app" || raw == "quit" || raw == "exit")
            {
                return "close_window";
            }
            if (raw == "wait_closed" || raw == "wait_window_closed")
            {
                return "wait_window_closed";
            }
            if (raw == "sleep" || raw == "sleep_ms" || raw == "wait" || raw == "wait_ms")
            {
                return "sleep_ms";
            }
            if (raw == "type")
            {
                return hasSelectors ? "type_text" : "physical_type";
            }
            if (raw == "open" || raw == "start" || raw == "launch" || raw == "start_app" || raw == "launch_app")
            {
                return "launch_app";
            }
            if (raw == "move" || raw == "move_to_monitor" || raw == "move_window" ||
                raw == "move_resize" || raw == "set_bounds" || raw == "reposition")
            {
                return "move_window";
            }
            if (raw == "resize" || raw == "resize_window")
            {
                return "resize_window";
            }
            if (raw == "maximize" || raw == "minimize" || raw == "restore" || raw == "window_state")
            {
                return "window_state";
            }
            if (raw == "fill" || raw == "write" || raw == "input" || raw == "enter_text")
            {
                return "set_value";
            }
            if (raw == "physical_click" || raw == "cu_physical_click" || raw == "bg_physical_click")
            {
                return "physical_click";
            }
            if (raw == "physical_type" || raw == "cu_physical_type" || raw == "bg_physical_type" ||
                raw == "hotkey" || raw == "key_combo" || raw == "press" || raw == "shortcut" || raw == "send_keys")
            {
                return "physical_type";
            }
            if (raw == "drag" || raw == "physical_drag" || raw == "cu_physical_drag" || raw == "stroke")
            {
                return "drag_and_drop";
            }
            if (raw == "wheel" || raw == "scroll_wheel" || raw == "physical_scroll" || raw == "cu_physical_scroll")
            {
                return "mouse_wheel";
            }
            if (raw == "scroll")
            {
                return (!hasSelectors || hasAnyCoords) ? "mouse_wheel" : "scroll";
            }
            if (raw == "send_keys_post")
            {
                return "type_text";
            }
            if (raw == "click_at")
            {
                if (hasAnyCoords) return "click_at";
                return hasSelectors ? "invoke" : "click_at";
            }
            if (raw == "click" || raw == "invoke")
            {
                return (!hasSelectors && hasAnyCoords) ? "click_at" : "invoke";
            }
            if (raw == "double_click_at" || raw == "double_click")
            {
                if (hasAnyCoords) return "double_click_at";
                return hasSelectors ? "double_click" : "double_click_at";
            }
            if (raw == "right_click_at" || raw == "right_click")
            {
                if (hasAnyCoords) return "right_click_at";
                return hasSelectors ? "right_click" : "right_click_at";
            }
            if (raw == "middle_click_at" || raw == "middle_click")
            {
                if (hasAnyCoords) return "middle_click_at";
                return hasSelectors ? "middle_click" : "middle_click_at";
            }
            return raw;
        }

        private static int ComputeSplitButtonPrimaryX(NativeMethods.RECT rc)
        {
            int w = rc.Right - rc.Left;
            if (w <= 12) return (rc.Left + rc.Right) / 2;
            int offset = Math.Max(6, Math.Min(w - 6, (int)(w * 0.30)));
            return rc.Left + offset;
        }

        private static IntPtr ExtractWindowHwndFromDict(Dictionary<string, object> win)
        {
            if (win == null) return IntPtr.Zero;
            if (win.ContainsKey("hwnd_int") && win["hwnd_int"] != null)
            {
                IntPtr h = ParseHwndValue(win["hwnd_int"]);
                if (h != IntPtr.Zero) return h;
            }
            if (win.ContainsKey("hwnd") && win["hwnd"] != null)
            {
                return ParseHwndValue(win["hwnd"]);
            }
            return IntPtr.Zero;
        }

        private static List<Dictionary<string, object>> ComputeSpawnedWindows(
            List<Dictionary<string, object>> beforeWindows,
            List<Dictionary<string, object>> afterWindows,
            IntPtr targetWindowHwnd)
        {
            List<Dictionary<string, object>> spawned = new List<Dictionary<string, object>>();
            if (afterWindows == null || afterWindows.Count == 0)
            {
                return spawned;
            }

            HashSet<long> beforeSet = new HashSet<long>();
            if (beforeWindows != null)
            {
                for (int i = 0; i < beforeWindows.Count; i++)
                {
                    IntPtr h = ExtractWindowHwndFromDict(beforeWindows[i]);
                    if (h != IntPtr.Zero)
                    {
                        beforeSet.Add(h.ToInt64());
                    }
                }
            }
            if (targetWindowHwnd != IntPtr.Zero)
            {
                beforeSet.Add(targetWindowHwnd.ToInt64());
            }

            HashSet<long> seenNew = new HashSet<long>();
            for (int i = 0; i < afterWindows.Count; i++)
            {
                Dictionary<string, object> win = afterWindows[i];
                IntPtr h = ExtractWindowHwndFromDict(win);
                if (h != IntPtr.Zero && !beforeSet.Contains(h.ToInt64()) && !seenNew.Contains(h.ToInt64()))
                {
                    seenNew.Add(h.ToInt64());
                    spawned.Add(win);
                }
            }
            return spawned;
        }

        private static IntPtr SelectNewestPopupHwnd(List<Dictionary<string, object>> spawned)
        {
            if (spawned == null || spawned.Count == 0) return IntPtr.Zero;
            IntPtr firstValid = IntPtr.Zero;
            for (int i = 0; i < spawned.Count; i++)
            {
                Dictionary<string, object> w = spawned[i];
                IntPtr h = ExtractWindowHwndFromDict(w);
                if (h == IntPtr.Zero || !NativeMethods.IsWindow(h) || !NativeMethods.IsWindowVisible(h))
                {
                    continue;
                }
                if (firstValid == IntPtr.Zero) firstValid = h;
                string cls = (w.ContainsKey("class_name") && w["class_name"] != null)
                    ? w["class_name"].ToString()
                    : NativeMethods.GetWindowClass(h);
                if (!string.Equals(cls, "SysShadow", StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(cls, "tooltips_class32", StringComparison.OrdinalIgnoreCase))
                {
                    return h;
                }
            }
            return firstValid;
        }

        private static bool HasOptionInSnapshotAfterOptions(Dictionary<string, object> p, string key)
        {
            if (p == null || !p.ContainsKey("snapshot_after_options") || p["snapshot_after_options"] == null)
            {
                return false;
            }
            Dictionary<string, object> opts = AsStringDict(p["snapshot_after_options"]);
            return opts != null && opts.ContainsKey(key) && opts[key] != null;
        }

        private static readonly HashSet<string> ValidNormalizedActions = new HashSet<string>(StringComparer.Ordinal)
        {
            "click", "double_click", "right_click", "middle_click", "type_text", "set_value",
            "read", "read_value", "toggle", "select", "add_to_selection", "remove_from_selection",
            "expand", "collapse", "scroll", "drag_and_drop", "focus",
            "physical_click", "physical_type",
            "key_down", "key_up", "mouse_move", "mouse_down", "mouse_up",
            "expect", "wait_el",
            "watch", "wait_change", "wait_for", "wait_for_window", "wait_window_closed", "launch_app", "close_window",
            "move_window", "resize_window", "window_state",
            "invoke", "click_at", "double_click_at", "right_click_at", "middle_click_at",
            "win32_click", "win32_click_at", "msaa_default_action", "msaa_set_value", "win32_set_text",
            "send_keys_post", "mouse_wheel"
        };

        private static readonly HashSet<string> ValidBatchOnlyActions = new HashSet<string>(StringComparer.Ordinal)
        {
            "sleep_ms", "observe", "cu_observe", "find", "grid_get",
            "screenshot", "bg_screenshot", "cu_screenshot", "cu_watch"
        };

        private static bool IsValidActionName(string normalizedAction, bool isBatchStep)
        {
            if (string.IsNullOrEmpty(normalizedAction)) return false;
            if (ValidNormalizedActions.Contains(normalizedAction)) return true;
            if (isBatchStep && ValidBatchOnlyActions.Contains(normalizedAction)) return true;
            return false;
        }

        private static string BuildInvalidActionErrorMessage(string rawAction, bool isBatchStep)
        {
            string label = string.IsNullOrEmpty(rawAction) ? "(missing)" : ("'" + rawAction + "'");
            string validList = "click, double_click, right_click, middle_click, type_text, set_value, read_value, toggle, select, expand, collapse, scroll, drag_and_drop, physical_click, physical_type, key_down, key_up, mouse_move, mouse_down, mouse_up, move_window, resize_window, window_state, close_window, expect, wait_el, watch (aliases: invoke, click_at, double_click_at, right_click_at, middle_click_at, physical_drag, physical_scroll, win32_click, win32_click_at, msaa_default_action, send_keys_post, mouse_wheel" +
                (isBatchStep ? ", find, grid_get, observe, screenshot, sleep_ms" : "") + ")";
            return "Unknown or missing action " + label + ". Valid actions: " + validList +
                ". Syntax: { action: \"click\"|\"type_text\"|..., ref_id: \"@s1:...\" } or { action: \"click_at\", hwnd: \"0x...\", x: 100, y: 200 }.";
        }

        private static Dictionary<string, object> BuildInvalidActionResponse(string rawAction, bool inBatch, Stopwatch sw)
        {
            if (sw != null) sw.Stop();
            Dictionary<string, object> errRes = new Dictionary<string, object>();
            errRes["ok"] = false;
            errRes["action"] = rawAction ?? "";
            errRes["error_code"] = "INVALID_ACTION";
            errRes["error"] = BuildInvalidActionErrorMessage(rawAction, inBatch);
            errRes["recovery_hint"] = "Usa un'azione valida di cu_run (invoke, set_value, type, click, drag_and_drop, move_window, resize_window, window_state, launch_app, close_window, expect, wait_el, physical_click, physical_type, ...).";
            errRes["method_used"] = "Validation_InvalidAction";
            errRes["duration_ms"] = sw != null ? sw.ElapsedMilliseconds : 0L;
            errRes["focus_stolen"] = false;
            return errRes;
        }

        private static bool HasPopulatedPopupNodes(Dictionary<string, object> popupSnap)
        {
            if (popupSnap == null) return false;
            object okObj;
            if (popupSnap.TryGetValue("ok", out okObj) && okObj is bool && !(bool)okObj)
            {
                return false;
            }
            object countObj;
            if (popupSnap.TryGetValue("node_count", out countObj) && countObj != null)
            {
                int cnt = 0;
                try { cnt = Convert.ToInt32(countObj, CultureInfo.InvariantCulture); } catch { cnt = 0; }
                if (cnt > 0) return true;
            }
            object nodesObj;
            if (popupSnap.TryGetValue("nodes", out nodesObj) && nodesObj is ICollection)
            {
                if (((ICollection)nodesObj).Count > 0) return true;
            }
            return false;
        }

        private static Dictionary<string, object> BuildPopupRedirectedSnapshotAfterSummary(
            IntPtr mainWindowHwnd,
            Dictionary<string, object> popupSnap)
        {
            Dictionary<string, object> summary = new Dictionary<string, object>();
            summary["ok"] = true;
            if (mainWindowHwnd != IntPtr.Zero)
            {
                summary["hwnd"] = FormatHwnd(mainWindowHwnd);
            }
            summary["omitted_main_window_nodes"] = true;
            summary["redirected_to"] = "popup_snapshot";
            if (popupSnap != null)
            {
                if (popupSnap.ContainsKey("hwnd") && popupSnap["hwnd"] != null)
                {
                    summary["popup_hwnd"] = popupSnap["hwnd"];
                }
                if (popupSnap.ContainsKey("snapshot_id") && popupSnap["snapshot_id"] != null)
                {
                    summary["popup_snapshot_id"] = popupSnap["snapshot_id"];
                }
                if (popupSnap.ContainsKey("node_count") && popupSnap["node_count"] != null)
                {
                    summary["popup_node_count"] = popupSnap["node_count"];
                }
                if (popupSnap.ContainsKey("title") && popupSnap["title"] != null)
                {
                    summary["popup_title"] = popupSnap["title"];
                }
                if (popupSnap.ContainsKey("class_name") && popupSnap["class_name"] != null)
                {
                    summary["popup_class_name"] = popupSnap["class_name"];
                }
            }
            return summary;
        }

        private static bool ContainsSpecialKeyTokens(string text)
        {
            if (string.IsNullOrEmpty(text)) return false;
            if (text.IndexOf('\n') >= 0 || text.IndexOf((char)27) >= 0) return true;
            string[] tokens = new string[] { "{ESC}", "{ESCAPE}", "{ENTER}", "{RETURN}", "{TAB}", "{BACKSPACE}", "{BS}", "{DEL}", "{DELETE}" };
            for (int i = 0; i < tokens.Length; i++)
            {
                if (text.IndexOf(tokens[i], StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private static bool HasRealPopupWindow(List<Dictionary<string, object>> spawned)
        {
            if (spawned == null || spawned.Count == 0) return false;
            for (int i = 0; i < spawned.Count; i++)
            {
                Dictionary<string, object> w = spawned[i];
                IntPtr h = ExtractWindowHwndFromDict(w);
                if (h == IntPtr.Zero || !NativeMethods.IsWindow(h) || !NativeMethods.IsWindowVisible(h))
                {
                    continue;
                }
                string cls = (w != null && w.ContainsKey("class_name") && w["class_name"] != null)
                    ? w["class_name"].ToString()
                    : NativeMethods.GetWindowClass(h);
                if (!string.Equals(cls, "SysShadow", StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(cls, "tooltips_class32", StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(cls, "ToolTip", StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            return false;
        }

        private static bool IsModalOrConfirmDialogTitle(string title)
        {
            if (string.IsNullOrWhiteSpace(title)) return false;
            string low = title.Trim().ToLowerInvariant();
            string[] modalTokens = new string[]
            {
                "salva", "save", "errore", "error", "conferma", "confirm",
                "attenzione", "warning", "avviso", "uac", "controllo dell'account",
                "user account control", "elimina", "delete", "sostituire", "replace",
                "overwrite", "sovrascrivi"
            };
            for (int i = 0; i < modalTokens.Length; i++)
            {
                if (low.IndexOf(modalTokens[i], StringComparison.Ordinal) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private static bool HasBatchBlockingPopupWindow(
            List<Dictionary<string, object>> spawned,
            IntPtr targetHwnd,
            bool atomicPhysical)
        {
            if (spawned == null || spawned.Count == 0) return false;
            bool targetEnabled = (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd) || NativeMethods.IsWindowEnabled(targetHwnd));

            for (int i = 0; i < spawned.Count; i++)
            {
                Dictionary<string, object> w = spawned[i];
                IntPtr h = ExtractWindowHwndFromDict(w);
                if (h == IntPtr.Zero || !NativeMethods.IsWindow(h) || !NativeMethods.IsWindowVisible(h))
                {
                    continue;
                }
                string cls = (w != null && w.ContainsKey("class_name") && w["class_name"] != null)
                    ? w["class_name"].ToString()
                    : NativeMethods.GetWindowClass(h);
                if (string.Equals(cls, "SysShadow", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "tooltips_class32", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "ToolTip", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "msctls_statusbar32", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                // True Win32 modal dialog (#32770) or disabled target window always interrupts batch.
                if (string.Equals(cls, "#32770", StringComparison.Ordinal) || !targetEnabled)
                {
                    return true;
                }

                string title = (w != null && w.ContainsKey("title") && w["title"] != null)
                    ? w["title"].ToString()
                    : NativeMethods.GetWindowTitle(h);
                if (IsModalOrConfirmDialogTitle(title))
                {
                    return true;
                }

                // Non-modal light-dismiss flyouts, menus, dropdowns, and tooltips while target remains enabled
                // must NOT trigger stopped_on_popup inside a batch.
                bool isLightDismissNonModal =
                    PopupMenuClasses.Contains(cls) ||
                    ShellTrayPopupClasses.Contains(cls) ||
                    cls.IndexOf("Popup", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    cls.IndexOf("Tooltip", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    cls.IndexOf("DropDown", StringComparison.OrdinalIgnoreCase) >= 0;
                if (isLightDismissNonModal)
                {
                    continue;
                }

                NativeMethods.RECT rc;
                if (NativeMethods.GetWindowRect(h, out rc))
                {
                    int wPx = rc.Right - rc.Left;
                    int hPx = rc.Bottom - rc.Top;
                    if (wPx <= 320 && hPx <= 160 && string.IsNullOrWhiteSpace(title))
                    {
                        continue;
                    }
                }

                if (atomicPhysical && string.IsNullOrWhiteSpace(title))
                {
                    int exStyle = NativeMethods.GetWindowLongW(h, NativeMethods.GWL_EXSTYLE);
                    bool hasModalFrame = (exStyle & 0x00000001) != 0; // WS_EX_DLGMODALFRAME
                    if (!hasModalFrame)
                    {
                        continue;
                    }
                }

                return true;
            }
            return false;
        }

        private static void PromoteBlockingDialogFromChildSnapshots(Dictionary<string, object> res)
        {
            if (res == null) return;
            string[] childKeys = new string[] { "snapshot_after", "popup_snapshot" };
            for (int i = 0; i < childKeys.Length; i++)
            {
                string key = childKeys[i];
                if (!res.ContainsKey(key)) continue;
                Dictionary<string, object> child = res[key] as Dictionary<string, object>;
                if (child == null) continue;

                bool hadBlocking = false;
                if (child.ContainsKey("blocking_dialog"))
                {
                    if (!res.ContainsKey("blocking_dialog") && child["blocking_dialog"] != null)
                    {
                        res["blocking_dialog"] = child["blocking_dialog"];
                    }
                    child.Remove("blocking_dialog");
                    hadBlocking = true;
                }
                if (child.ContainsKey("blocking_modal"))
                {
                    if (!res.ContainsKey("blocking_modal") && child["blocking_modal"] != null)
                    {
                        res["blocking_modal"] = child["blocking_modal"];
                    }
                    child.Remove("blocking_modal");
                    hadBlocking = true;
                }
                if (hadBlocking && child.ContainsKey("hint") && child["hint"] != null)
                {
                    string childHint = child["hint"].ToString();
                    if (childHint.StartsWith("ATTENZIONE: dialog modale bloccante attiva", StringComparison.Ordinal))
                    {
                        if (!res.ContainsKey("hint"))
                        {
                            res["hint"] = childHint;
                        }
                        child.Remove("hint");
                    }
                }
            }
        }

        private void EnsureAutoPopupSnapshotAndHint(Dictionary<string, object> res, Dictionary<string, object> p)
        {
            if (res == null || !res.ContainsKey("spawned_windows")) return;
            List<Dictionary<string, object>> spawned = res["spawned_windows"] as List<Dictionary<string, object>>;
            if (spawned == null || spawned.Count == 0) return;

            IntPtr newestPopupHwnd = SelectNewestPopupHwnd(spawned);
            if (newestPopupHwnd == IntPtr.Zero) return;

            if (!res.ContainsKey("popup_snapshot") || res["popup_snapshot"] == null)
            {
                Dictionary<string, object> popupSnap = BuildPopupSnapshotResult(newestPopupHwnd, p);
                if (popupSnap != null)
                {
                    res["popup_snapshot"] = popupSnap;
                    if (res.ContainsKey("snapshot_after") && HasPopulatedPopupNodes(popupSnap))
                    {
                        IntPtr mainHwnd = res.ContainsKey("hwnd") ? ParseHwndValue(res["hwnd"]) : IntPtr.Zero;
                        res["snapshot_after"] = BuildPopupRedirectedSnapshotAfterSummary(mainHwnd, popupSnap);
                    }
                }
            }
            res["hint"] = "Popup aperto (hwnd=" + FormatHwnd(newestPopupHwnd) + "): invoca direttamente il ref_id desiderato da popup_snapshot con cu_run.";
        }

        private bool TryUiaGetValue(IntPtr el, out string currentVal)
        {
            currentVal = "";
            if (el == IntPtr.Zero) return false;
            string v = UiaCom.ValueGetCurrentValue(el);
            if (v != null)
            {
                currentVal = v;
                return true;
            }
            string inspectedVal = null;
            int ct = UiaCom.GetElementControlType(el);
            InspectElementPatterns(el, ct, "", true, out inspectedVal);
            if (inspectedVal != null)
            {
                currentVal = inspectedVal;
                return true;
            }
            return false;
        }

        private bool WaitForElementValueReflect(
            IntPtr el,
            string beforeVal,
            string expectedVal,
            bool hasBeforeVal,
            int maxWaitMs,
            bool preferFastRead,
            out string observedVal)
        {
            observedVal = null;
            if (el == IntPtr.Zero) return false;

            string targetExpected = expectedVal ?? "";
            bool readOk = preferFastRead ? TryReadElementValueFast(el, out observedVal) : TryUiaGetValue(el, out observedVal);
            if (!readOk || observedVal == null)
            {
                return false;
            }

            // Fast-path 0ms: value already equals expected or already changed from beforeVal
            if (string.Equals(observedVal, targetExpected, StringComparison.Ordinal))
            {
                return true;
            }
            if (!hasBeforeVal || !string.Equals(observedVal, beforeVal ?? "", StringComparison.Ordinal))
            {
                return true;
            }

            if (maxWaitMs <= 0)
            {
                return true;
            }

            // Adaptive micro-polling for asynchronous accessibility bridges (Chromium/Electron/WebView2/WinUI3)
            int[] steps = new int[] { 15, 25, 40, 40 };
            int elapsed = 0;
            for (int i = 0; i < steps.Length && elapsed < maxWaitMs; i++)
            {
                int sleepMs = Math.Min(steps[i], maxWaitMs - elapsed);
                if (sleepMs <= 0) break;
                Thread.Sleep(sleepMs);
                elapsed += sleepMs;

                string nextVal;
                bool nextOk = preferFastRead ? TryReadElementValueFast(el, out nextVal) : TryUiaGetValue(el, out nextVal);
                if (!nextOk || nextVal == null)
                {
                    break;
                }
                observedVal = nextVal;
                if (string.Equals(observedVal, targetExpected, StringComparison.Ordinal) ||
                    !string.Equals(observedVal, beforeVal ?? "", StringComparison.Ordinal))
                {
                    return true;
                }
            }
            return true;
        }

        private static void SendPhysicalCtrlABack()
        {
            const ushort VK_CONTROL = 0x11;
            const ushort VK_A = 0x41;
            NativeMethods.INPUT[] ctrlA = new NativeMethods.INPUT[4];
            ctrlA[0].type = NativeMethods.INPUT_KEYBOARD;
            ctrlA[0].U.ki.wVk = VK_CONTROL;
            ctrlA[0].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            ctrlA[1].type = NativeMethods.INPUT_KEYBOARD;
            ctrlA[1].U.ki.wVk = VK_A;
            ctrlA[1].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            ctrlA[2].type = NativeMethods.INPUT_KEYBOARD;
            ctrlA[2].U.ki.wVk = VK_A;
            ctrlA[2].U.ki.dwFlags = NativeMethods.KEYEVENTF_KEYUP;
            ctrlA[2].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            ctrlA[3].type = NativeMethods.INPUT_KEYBOARD;
            ctrlA[3].U.ki.wVk = VK_CONTROL;
            ctrlA[3].U.ki.dwFlags = NativeMethods.KEYEVENTF_KEYUP;
            ctrlA[3].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            NativeMethods.SendInput(4, ctrlA, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
            Thread.Sleep(15);

            NativeMethods.INPUT[] backInputs = new NativeMethods.INPUT[2];
            backInputs[0].type = NativeMethods.INPUT_KEYBOARD;
            backInputs[0].U.ki.wVk = NativeMethods.VK_BACK;
            backInputs[0].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            backInputs[1].type = NativeMethods.INPUT_KEYBOARD;
            backInputs[1].U.ki.wVk = NativeMethods.VK_BACK;
            backInputs[1].U.ki.dwFlags = NativeMethods.KEYEVENTF_KEYUP;
            backInputs[1].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            NativeMethods.SendInput(2, backInputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
            Thread.Sleep(20);
        }

        private void PrepareWindowlessElementForTyping(
            IntPtr el,
            IntPtr targetWindowHwnd,
            bool clearFirst,
            bool allowPhysicalFallback,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            Dictionary<string, object> extraData)
        {
            if (el == IntPtr.Zero) return;

            if (clearFirst)
            {
                string clearMethod;
                TryUiaSetValue(el, "", out clearMethod);
                string afterUiaClear;
                if (TryUiaGetValue(el, out afterUiaClear) && afterUiaClear.Length == 0 && extraData != null)
                {
                    extraData["uia_cleared"] = true;
                }
            }

            bool focused = UiaCom.TryElementSetFocus(el);
            if (focused && extraData != null)
            {
                extraData["uia_set_focus"] = true;
            }

            bool canPostToTarget = targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd) && !IsLikelyNonPostMessageWindow(targetWindowHwnd);
            if (canPostToTarget)
            {
                NativeMethods.RECT elRc = UiaCom.GetElementBounds(el);
                if (elRc.Right > elRc.Left && elRc.Bottom > elRc.Top)
                {
                    NativeMethods.POINT ptClient = new NativeMethods.POINT();
                    ptClient.X = (elRc.Left + elRc.Right) / 2;
                    ptClient.Y = (elRc.Top + elRc.Bottom) / 2;
                    if (NativeMethods.ScreenToClient(targetWindowHwnd, ref ptClient) && ptClient.X >= 0 && ptClient.Y >= 0)
                    {
                        IntPtr lParamClick = NativeMethods.MakeLParam(ptClient.X, ptClient.Y);
                        NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_MOUSEMOVE, IntPtr.Zero, lParamClick);
                        NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParamClick);
                        Thread.Sleep(15);
                        NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParamClick);
                        Thread.Sleep(25);
                        if (extraData != null)
                        {
                            extraData["pre_focus_click"] = true;
                        }
                    }
                }
            }

            if (clearFirst)
            {
                string currentVal;
                if (TryUiaGetValue(el, out currentVal) && currentVal.Length > 0)
                {
                    if (canPostToTarget)
                    {
                        const ushort VK_END = 0x23;
                        NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(VK_END), new IntPtr(0x014F0001));
                        NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_KEYUP, new IntPtr(VK_END), new IntPtr(unchecked((long)0xC14F0001L)));
                        int backCount = Math.Min(64, currentVal.Length + 4);
                        for (int bi = 0; bi < backCount; bi++)
                        {
                            NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_BACK), new IntPtr(0x000E0001));
                            NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_BACK), new IntPtr(unchecked((long)0xC00E0001L)));
                        }
                        Thread.Sleep(25);
                        if (extraData != null)
                        {
                            extraData["post_end_back_clear"] = backCount;
                        }
                    }

                    string afterBackVal;
                    if (TryUiaGetValue(el, out afterBackVal) && afterBackVal.Length > 0 &&
                        allowPhysicalFallback && targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
                    {
                        PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(targetWindowHwnd, p);
                        if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
                        {
                            return;
                        }
                        IDisposable lockScope = null;
                        bool ownsScope = (_physicalScopeDepth == 0);
                        if (ownsScope)
                        {
                            lockScope = InputLockGuard.EnterScope(4500);
                        }
                        else
                        {
                            TrackPhysicalTargetWindow(_outerPhysicalSnapshot, targetWindowHwnd, physSnap.WasIconic);
                            HeartbeatPhysicalScope(4500);
                        }
                        _physicalScopeDepth++;
                        try
                        {
                            AcquireForegroundReliable(targetWindowHwnd);
                            if (before != null)
                            {
                                before.FocusStolenForced = true;
                                if (string.IsNullOrEmpty(before.Reason)) before.Reason = "UIA_VALUE_CLEAR_REQUIRED";
                            }
                            NativeMethods.RECT rcClick = UiaCom.GetElementBounds(el);
                            bool guardOk = true;
                            if (rcClick.Right > rcClick.Left && rcClick.Bottom > rcClick.Top)
                            {
                                int elCx = (rcClick.Left + rcClick.Right) / 2;
                                int elCy = (rcClick.Top + rcClick.Bottom) / 2;
                                string fgDiag;
                                string hitDiag;
                                guardOk = VerifyPreSendInputGuard(targetWindowHwnd, true, elCx, elCy, out fgDiag, out hitDiag);
                                if (guardOk)
                                {
                                    ExecutePhysicalMouseClick(elCx, elCy, "left");
                                    Thread.Sleep(20);
                                }
                            }
                            else
                            {
                                string fgDiag;
                                string hitDiag;
                                guardOk = VerifyPreSendInputGuard(targetWindowHwnd, false, 0, 0, out fgDiag, out hitDiag);
                            }
                            if (guardOk)
                            {
                                SendPhysicalCtrlABack();
                                if (extraData != null)
                                {
                                    extraData["physical_ctrl_a_clear"] = true;
                                }
                            }
                            else if (before != null)
                            {
                                before.FocusStolenForced = false;
                            }
                        }
                        finally
                        {
                            _physicalScopeDepth--;
                            if (ownsScope)
                            {
                                RestorePhysicalSnapshot(physSnap);
                                if (lockScope != null)
                                {
                                    try { lockScope.Dispose(); } catch { }
                                }
                            }
                        }
                    }
                }
            }
        }

        private static int GetToggleStateSafe(IntPtr el)
        {
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_TogglePatternId);
            if (pat == IntPtr.Zero) return -1;
            try
            {
                int state = -1;
                int hr = UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 4)(pat, out state);
                return hr == 0 ? state : -1;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private static int GetExpandStateSafe(IntPtr el)
        {
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ExpandCollapsePatternId);
            if (pat == IntPtr.Zero) return -1;
            try
            {
                int state = -1;
                int hr = UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 5)(pat, out state);
                return hr == 0 ? state : -1;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryInvokeSplitButton(
            IntPtr el,
            IntPtr elHwnd,
            IntPtr targetWindowHwnd,
            bool useMsaaFallback,
            bool useWin32Fallback,
            bool allowPhysicalFallback,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            out string methodUsed,
            out string telemetryReason,
            Dictionary<string, object> extraData)
        {
            methodUsed = "None";
            telemetryReason = GetStringParam(p, "reason", "");

            NativeMethods.RECT sbRc = UiaCom.GetElementBounds(el);
            int sbW = sbRc.Right - sbRc.Left;
            int sbH = sbRc.Bottom - sbRc.Top;
            int primaryX = ComputeSplitButtonPrimaryX(sbRc);
            int primaryY = sbRc.Top + (sbH / 2);

            // 1. Check if SplitButton exposes an explicit primary child Button in its left region
            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            if (walker != IntPtr.Zero)
            {
                IntPtr child = IntPtr.Zero;
                try
                {
                    child = UiaCom.WalkerGetFirstChild(walker, el);
                    IntPtr primaryChild = IntPtr.Zero;
                    int bestChildLeft = int.MaxValue;
                    while (child != IntPtr.Zero)
                    {
                        IntPtr next = UiaCom.WalkerGetNextSibling(walker, child);
                        bool keep = false;
                        try
                        {
                            int childCt = UiaCom.GetElementControlType(child);
                            if (childCt == 50000 && UiaCom.GetElementIsEnabled(child))
                            {
                                NativeMethods.RECT cRc = UiaCom.GetElementBounds(child);
                                int cCx = (cRc.Left + cRc.Right) / 2;
                                if (sbW <= 0 || cCx <= sbRc.Left + ((sbW * 72) / 100))
                                {
                                    if (cRc.Left < bestChildLeft)
                                    {
                                        UiaCom.SafeRelease(ref primaryChild);
                                        primaryChild = child;
                                        bestChildLeft = cRc.Left;
                                        keep = true;
                                    }
                                }
                            }
                        }
                        finally
                        {
                            if (!keep)
                            {
                                UiaCom.SafeRelease(ref child);
                            }
                        }
                        child = next;
                    }

                    if (primaryChild != IntPtr.Zero)
                    {
                        try
                        {
                            string childMethod;
                            if (TryUiaInvoke(primaryChild, out childMethod))
                            {
                                methodUsed = "UIA_SplitButton_PrimaryChildInvoke";
                                extraData["split_button_handled"] = true;
                                return true;
                            }
                        }
                        finally
                        {
                            UiaCom.SafeRelease(ref primaryChild);
                        }
                    }
                }
                finally
                {
                    UiaCom.SafeRelease(ref child);
                    UiaCom.SafeRelease(ref walker);
                }
            }

            // 2. Try UIA InvokePattern WITH observable effect verification (never blindly trust S_OK on SplitButton)
            uint sbPid = 0;
            if (targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
            {
                NativeMethods.GetWindowThreadProcessId(targetWindowHwnd, out sbPid);
            }
            string beforeName = UiaCom.GetElementName(el);
            string beforeVal = UiaCom.ValueGetCurrentValue(el);
            string beforeWinTitle = targetWindowHwnd != IntPtr.Zero ? NativeMethods.GetWindowTitle(targetWindowHwnd) : "";
            int beforeToggle = GetToggleStateSafe(el);
            int beforeExpand = GetExpandStateSafe(el);
            List<Dictionary<string, object>> beforeSbWins = sbPid > 0 ? GetVisibleTopLevelWindowsByPid((int)sbPid) : null;

            string uiaInvokeMethod;
            bool invokeHrOk = TryUiaInvoke(el, out uiaInvokeMethod);
            if (invokeHrOk)
            {
                Thread.Sleep(25);
                string afterName = UiaCom.GetElementName(el);
                string afterVal = UiaCom.ValueGetCurrentValue(el);
                string afterWinTitle = targetWindowHwnd != IntPtr.Zero ? NativeMethods.GetWindowTitle(targetWindowHwnd) : "";
                int afterToggle = GetToggleStateSafe(el);
                int afterExpand = GetExpandStateSafe(el);
                bool spawnedChanged = false;
                if (sbPid > 0)
                {
                    List<Dictionary<string, object>> afterSbWins = GetVisibleTopLevelWindowsByPid((int)sbPid);
                    spawnedChanged = ComputeSpawnedWindows(beforeSbWins, afterSbWins, targetWindowHwnd).Count > 0;
                }

                if (spawnedChanged ||
                    !string.Equals(beforeName, afterName, StringComparison.Ordinal) ||
                    !string.Equals(beforeVal, afterVal, StringComparison.Ordinal) ||
                    !string.Equals(beforeWinTitle, afterWinTitle, StringComparison.Ordinal) ||
                    beforeToggle != afterToggle ||
                    beforeExpand != afterExpand)
                {
                    methodUsed = "UIA_SplitButton_InvokePattern_Verified";
                    extraData["split_button_handled"] = true;
                    return true;
                }
            }

            // 3. Targeted Win32 PostMessage click on the primary LEFT region (~30% from left)
            if (useWin32Fallback && sbW > 0 && sbH > 0 && targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
            {
                NativeMethods.RECT winRc;
                NativeMethods.GetWindowRect(targetWindowHwnd, out winRc);
                long winArea = (long)Math.Max(1, winRc.Right - winRc.Left) * (long)Math.Max(1, winRc.Bottom - winRc.Top);
                IntPtr hitChild = (elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd))
                    ? elHwnd
                    : ResolveChildWindowAtScreenPoint(targetWindowHwnd, primaryX, primaryY, winArea);

                if (!IsLikelyNonPostMessageWindow(hitChild))
                {
                    NativeMethods.POINT ptClient = new NativeMethods.POINT();
                    ptClient.X = primaryX;
                    ptClient.Y = primaryY;
                    if (NativeMethods.ScreenToClient(hitChild, ref ptClient) && ptClient.X >= 0 && ptClient.Y >= 0)
                    {
                        IntPtr lParam = NativeMethods.MakeLParam(ptClient.X, ptClient.Y);
                        NativeMethods.PostMessage(hitChild, NativeMethods.WM_MOUSEMOVE, IntPtr.Zero, lParam);
                        bool d = NativeMethods.PostMessage(hitChild, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParam);
                        Thread.Sleep(15);
                        bool u = NativeMethods.PostMessage(hitChild, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParam);
                        if (d && u)
                        {
                            methodUsed = "UIA_SplitButton_PrimaryLeftClick_PostMessage";
                            extraData["split_button_handled"] = true;
                            extraData["split_button_click_x"] = primaryX;
                            extraData["split_button_click_y"] = primaryY;
                            return true;
                        }
                    }
                }
            }

            // 4. Controlled foreground fallback if permitted (clicks primary left ~30% region)
            if (allowPhysicalFallback)
            {
                if (ExecuteControlledForegroundFallback(targetWindowHwnd, el, "invoke", "", false, p, before, out methodUsed, out telemetryReason))
                {
                    extraData["split_button_handled"] = true;
                    return true;
                }
            }

            // 5. MSAA DoDefaultAction only if InvokePattern was not present
            if (!invokeHrOk && useMsaaFallback && TryMsaaDefaultAction(el, out methodUsed))
            {
                extraData["split_button_handled"] = true;
                return true;
            }

            if (invokeHrOk)
            {
                methodUsed = "UIA_SplitButton_InvokePattern_Unverified";
                extraData["split_button_handled"] = true;
                return true;
            }
            return false;
        }

        private bool InvokePhysicalClickFallbackFromAction(
            IntPtr targetWindowHwnd,
            IntPtr el,
            string clickAction,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            Dictionary<string, object> extraData,
            bool inBatch,
            out string methodUsed,
            out string telemetryReason,
            out List<Dictionary<string, object>> preDetectedSpawned)
        {
            methodUsed = "None";
            telemetryReason = GetStringParam(p, "reason", "UIA_PATTERN_UNAVAILABLE");
            preDetectedSpawned = null;

            Dictionary<string, object> physParams = p != null ? new Dictionary<string, object>(p) : new Dictionary<string, object>();
            physParams["action"] = "physical_click";
            physParams["snapshot_after"] = false;
            if (!physParams.ContainsKey("detect_popup") || physParams["detect_popup"] == null)
            {
                physParams["detect_popup"] = !inBatch ||
                    clickAction == "right_click" ||
                    clickAction == "right_click_at" ||
                    IsShellWindow(targetWindowHwnd) ||
                    IsTransientMenuOrPopupWindow(targetWindowHwnd);
            }
            if (targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
            {
                physParams["hwnd"] = FormatHwnd(targetWindowHwnd);
            }

            if (clickAction == "right_click" || clickAction == "right_click_at")
            {
                physParams["button"] = "right";
            }
            else if (clickAction == "middle_click" || clickAction == "middle_click_at")
            {
                physParams["button"] = "middle";
            }
            else if (clickAction == "double_click" || clickAction == "double_click_at")
            {
                physParams["button"] = "double";
            }

            bool hasWinXY = physParams.ContainsKey("x") && physParams.ContainsKey("y") && physParams["x"] != null && physParams["y"] != null;
            bool hasScrXY = physParams.ContainsKey("screen_x") && physParams.ContainsKey("screen_y") && physParams["screen_x"] != null && physParams["screen_y"] != null;
            if (!hasWinXY && !hasScrXY && el != IntPtr.Zero)
            {
                NativeMethods.RECT elRc = UiaCom.GetElementBounds(el);
                if (elRc.Right > elRc.Left && elRc.Bottom > elRc.Top)
                {
                    int elCt = UiaCom.GetElementControlType(el);
                    string reqBtn = NormalizeMouseButtonName(GetStringParam(physParams, "button", "left"));
                    int cx = (elCt == 50031 && (reqBtn == "left" || reqBtn == "double"))
                        ? ComputeSplitButtonPrimaryX(elRc)
                        : ((elRc.Left + elRc.Right) / 2);
                    int cy = (elRc.Top + elRc.Bottom) / 2;
                    physParams.Remove("x");
                    physParams.Remove("y");
                    physParams["screen_x"] = cx;
                    physParams["screen_y"] = cy;
                    physParams["is_screen_coords"] = true;
                    physParams["relative_to_window"] = false;
                }
            }
            else if (hasWinXY && !hasScrXY && targetWindowHwnd != IntPtr.Zero &&
                     !GetBoolParam(physParams, "is_screen_coords", false) &&
                     (!physParams.ContainsKey("relative_to_window") || physParams["relative_to_window"] == null))
            {
                physParams["relative_to_window"] = true;
            }

            Dictionary<string, object> physRes = null;
            _suppressBeginActiveOpDepth++;
            try
            {
                physRes = ExecutePhysicalClickFromAction(physParams, inBatch);
            }
            finally
            {
                _suppressBeginActiveOpDepth--;
            }

            bool ok = physRes != null && physRes.ContainsKey("ok") && physRes["ok"] is bool && (bool)physRes["ok"];
            if (physRes != null)
            {
                if (physRes.ContainsKey("method_used") && physRes["method_used"] != null)
                {
                    methodUsed = physRes["method_used"].ToString();
                }
                else if (ok)
                {
                    methodUsed = "Physical_SendInput_Mouse";
                }
                if (physRes.ContainsKey("reason") && physRes["reason"] != null)
                {
                    telemetryReason = physRes["reason"].ToString();
                }
                if (ok && before != null)
                {
                    before.FocusStolenForced = true;
                    before.Reason = telemetryReason;
                }
                if (extraData != null)
                {
                    string[] copyKeys = new string[] {
                        "screen_x", "screen_y", "button", "hold_ms", "modifiers",
                        "physical_input_used", "z_order_restore_skipped_for_popup", "post_keys_sent",
                        "dismissed_transient_popup"
                    };
                    for (int k = 0; k < copyKeys.Length; k++)
                    {
                        string key = copyKeys[k];
                        if (physRes.ContainsKey(key) && physRes[key] != null)
                        {
                            extraData[key] = physRes[key];
                        }
                    }
                    if (!ok && physRes.ContainsKey("error") && physRes["error"] != null)
                    {
                        extraData["error"] = physRes["error"];
                    }
                    if (!ok && physRes.ContainsKey("error_code") && physRes["error_code"] != null)
                    {
                        extraData["error_code"] = physRes["error_code"];
                    }
                    if (!ok && physRes.ContainsKey("recovery_hint") && physRes["recovery_hint"] != null)
                    {
                        extraData["recovery_hint"] = physRes["recovery_hint"];
                    }
                    if (!ok && physRes.ContainsKey("requires_confirmation") && physRes["requires_confirmation"] != null)
                    {
                        extraData["requires_confirmation"] = physRes["requires_confirmation"];
                    }
                }
                if (physRes.ContainsKey("spawned_windows"))
                {
                    preDetectedSpawned = physRes["spawned_windows"] as List<Dictionary<string, object>>;
                }
            }
            return ok;
        }

        private static readonly HashSet<string> LaunchExcludedShellClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "Progman",
            "WorkerW",
            "NotifyIconOverflowWindow",
            "TopLevelWindowForOverflowXamlIsland",
            "Shell_InputSwitchTopLevelWindow"
        };

        private static bool IsExplorerFolderWindowClass(string cls)
        {
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "CabinetWClass", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "ExploreWClass", StringComparison.OrdinalIgnoreCase);
        }

        private static string FormatLaunchArgToken(string rawArg)
        {
            if (string.IsNullOrEmpty(rawArg)) return "";
            string s = rawArg.Trim();
            if (s.Length == 0) return "";
            if (s.Length >= 2 && s[0] == '"' && s[s.Length - 1] == '"')
            {
                return s;
            }
            bool needsQuotes = false;
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if (c == ' ' || c == '\t' || c == '"')
                {
                    needsQuotes = true;
                    break;
                }
            }
            if (!needsQuotes) return s;
            string escaped = s.Replace("\"", "\\\"");
            if (escaped.Length > 3 && escaped.EndsWith("\\", StringComparison.Ordinal))
            {
                escaped = escaped.TrimEnd('\\');
            }
            return "\"" + escaped + "\"";
        }

        private static string ExtractLaunchArgsString(Dictionary<string, object> p)
        {
            if (p == null || !p.ContainsKey("args") || p["args"] == null)
            {
                return "";
            }
            object rawArgs = p["args"];
            IList argsList = rawArgs as IList;
            if (argsList != null)
            {
                List<string> parts = new List<string>();
                for (int i = 0; i < argsList.Count; i++)
                {
                    if (argsList[i] == null) continue;
                    string tok = FormatLaunchArgToken(argsList[i].ToString());
                    if (tok.Length > 0)
                    {
                        parts.Add(tok);
                    }
                }
                return string.Join(" ", parts.ToArray()).Trim();
            }
            return rawArgs.ToString().Trim();
        }

        private static string ExtractExplorerFolderHint(string argsStr)
        {
            if (string.IsNullOrWhiteSpace(argsStr)) return "";
            string s = argsStr.Trim();
            string[] prefixes = new string[] { "/select,", "/root,", "/e,", "/n," };
            for (int i = 0; i < prefixes.Length; i++)
            {
                int idx = s.IndexOf(prefixes[i], StringComparison.OrdinalIgnoreCase);
                if (idx >= 0)
                {
                    s = s.Substring(idx + prefixes[i].Length).Trim();
                }
            }
            s = s.Trim('"').Trim();
            if (s.Length == 0) return "";
            try
            {
                if (File.Exists(s))
                {
                    string parent = Path.GetDirectoryName(s);
                    if (!string.IsNullOrEmpty(parent))
                    {
                        s = parent;
                    }
                }
            }
            catch { }
            string trimmed = s.TrimEnd('\\', '/');
            if (trimmed.Length == 0) return "";
            try
            {
                string leaf = Path.GetFileName(trimmed);
                if (!string.IsNullOrEmpty(leaf))
                {
                    return leaf;
                }
            }
            catch { }
            return trimmed;
        }

        private IntPtr FindVisibleExplorerWindow(HashSet<IntPtr> excludeExplorerHwnds, string titleHint, bool excludeHarness)
        {
            IntPtr matchedNew = IntPtr.Zero;
            IntPtr matchedTitle = IntPtr.Zero;

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }
                string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                if (!IsExplorerFolderWindowClass(cls))
                {
                    return true;
                }
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc) || (rc.Right - rc.Left) <= 20 || (rc.Bottom - rc.Top) <= 20)
                {
                    return true;
                }
                string title = NativeMethods.GetWindowTitle(hWnd) ?? "";
                bool isNew = (excludeExplorerHwnds == null || !excludeExplorerHwnds.Contains(hWnd));
                bool titleOk = !string.IsNullOrEmpty(titleHint) &&
                               title.IndexOf(titleHint, StringComparison.OrdinalIgnoreCase) >= 0;

                if (isNew && (string.IsNullOrEmpty(titleHint) || titleOk))
                {
                    matchedNew = hWnd;
                    return false;
                }
                if (isNew && matchedNew == IntPtr.Zero)
                {
                    matchedNew = hWnd;
                }
                if (titleOk && matchedTitle == IntPtr.Zero)
                {
                    matchedTitle = hWnd;
                }
                return true;
            });

            if (matchedNew != IntPtr.Zero) return matchedNew;
            return matchedTitle;
        }

        private static long ScoreLaunchCandidateWindow(IntPtr hWnd, string title, NativeMethods.RECT rc)
        {
            int style = NativeMethods.GetWindowLongW(hWnd, NativeMethods.GWL_STYLE);
            int exStyle = NativeMethods.GetWindowLongW(hWnd, NativeMethods.GWL_EXSTYLE);
            IntPtr owner = NativeMethods.GetWindow(hWnd, NativeMethods.GW_OWNER);

            long width = Math.Max(0, rc.Right - rc.Left);
            long height = Math.Max(0, rc.Bottom - rc.Top);
            long area = width * height;

            long score = Math.Min(500L, area / 2000L);
            bool hasCaption = (style & NativeMethods.WS_CAPTION) == NativeMethods.WS_CAPTION;
            if (hasCaption) score += 300;
            if ((style & NativeMethods.WS_THICKFRAME) != 0) score += 200;
            if ((style & NativeMethods.WS_SYSMENU) != 0) score += 150;
            if (!string.IsNullOrWhiteSpace(title)) score += 250;
            if (owner == IntPtr.Zero) score += 300;
            if ((exStyle & NativeMethods.WS_EX_TOOLWINDOW) == 0) score += 300;

            // Soft penalties for toolwindows, owned windows, or captionless popups (never hard-excluded)
            if ((exStyle & NativeMethods.WS_EX_TOOLWINDOW) != 0) score -= 450;
            if (owner != IntPtr.Zero) score -= 350;
            if ((style & NativeMethods.WS_POPUP) != 0 && !hasCaption && string.IsNullOrWhiteSpace(title)) score -= 400;

            return score;
        }

        private IntPtr FindVisibleWindowForLaunch(
            string waitTitleContains,
            string procBaseName,
            int startedPid,
            HashSet<long> excludeHwnds,
            bool excludeHarness,
            HashSet<uint> startedTreePids = null)
        {
            IntPtr matchedByPid = IntPtr.Zero;
            long matchedByPidScore = long.MinValue;
            IntPtr matchedByTitle = IntPtr.Zero;
            long matchedByTitleScore = long.MinValue;
            IntPtr matchedByProc = IntPtr.Zero;
            long matchedByProcScore = long.MinValue;
            bool isExplorerTarget = string.Equals(procBaseName, "explorer", StringComparison.OrdinalIgnoreCase);

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (excludeHwnds != null && excludeHwnds.Contains(hWnd.ToInt64()))
                {
                    return true;
                }
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }
                string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                if (LaunchExcludedShellClasses.Contains(cls))
                {
                    return true;
                }
                if (isExplorerTarget && !IsExplorerFolderWindowClass(cls))
                {
                    return true;
                }
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc) || (rc.Right - rc.Left) <= 20 || (rc.Bottom - rc.Top) <= 20)
                {
                    return true;
                }
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out pid);
                string exePath = NativeMethods.QueryProcessExePath(pid);
                string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
                if (excludeHarness && IsAntigravityProcess(procName, exePath))
                {
                    return true;
                }
                string procNoExt = procName.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)
                    ? procName.Substring(0, procName.Length - 4)
                    : procName;
                string title = NativeMethods.GetWindowTitle(hWnd);
                long candScore = ScoreLaunchCandidateWindow(hWnd, title, rc);

                bool pidInStartedTree = (startedPid > 0 && (int)pid == startedPid) ||
                                        (startedTreePids != null && startedTreePids.Contains(pid));
                if (pidInStartedTree)
                {
                    if (string.IsNullOrEmpty(waitTitleContains) || title.IndexOf(waitTitleContains, StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        if (candScore > matchedByPidScore)
                        {
                            matchedByPidScore = candScore;
                            matchedByPid = hWnd;
                        }
                    }
                }
                if (!string.IsNullOrEmpty(waitTitleContains) && title.IndexOf(waitTitleContains, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    if (candScore > matchedByTitleScore)
                    {
                        matchedByTitleScore = candScore;
                        matchedByTitle = hWnd;
                    }
                }
                if (!string.IsNullOrEmpty(procBaseName))
                {
                    bool procMatch = string.Equals(procNoExt, procBaseName, StringComparison.OrdinalIgnoreCase) ||
                                     procNoExt.IndexOf(procBaseName, StringComparison.OrdinalIgnoreCase) >= 0;
                    if (!procMatch &&
                        procBaseName.Equals("calc", StringComparison.OrdinalIgnoreCase) &&
                        (procNoExt.IndexOf("Calculator", StringComparison.OrdinalIgnoreCase) >= 0 ||
                         title.IndexOf("Calcolatrice", StringComparison.OrdinalIgnoreCase) >= 0 ||
                         title.IndexOf("Calculator", StringComparison.OrdinalIgnoreCase) >= 0))
                    {
                        procMatch = true;
                    }
                    if (procMatch && candScore > matchedByProcScore)
                    {
                        matchedByProcScore = candScore;
                        matchedByProc = hWnd;
                    }
                }
                return true;
            });

            if (matchedByPid != IntPtr.Zero) return matchedByPid;
            if (!string.IsNullOrEmpty(waitTitleContains)) return matchedByTitle;
            return matchedByProc;
        }

        private void AttachLaunchAppSnapshotIfAvailable(
            Dictionary<string, object> res,
            Dictionary<string, object> p,
            IntPtr targetHwnd)
        {
            if (res == null || targetHwnd == IntPtr.Zero) return;
            if (!NativeMethods.IsWindow(targetHwnd) || !NativeMethods.IsWindowVisible(targetHwnd))
            {
                res["snapshot_skipped_reason"] = "TRANSIENT_OR_UIA_UNAVAILABLE";
                return;
            }

            Dictionary<string, object> snap = BuildSnapshotAfterResult(p, targetHwnd, "");
            if (snap == null)
            {
                res["snapshot_skipped_reason"] = "TRANSIENT_OR_UIA_UNAVAILABLE";
                return;
            }

            bool snapOk = true;
            object okObj;
            if (snap.TryGetValue("ok", out okObj) && okObj is bool)
            {
                snapOk = (bool)okObj;
            }
            if (!snapOk)
            {
                // Transient splash/window or UIA ElementFromHandle failure right after launch:
                // degrade cleanly without emitting a noisy error block, preserving ok:true & hwnd.
                res["snapshot_skipped_reason"] = "TRANSIENT_OR_UIA_UNAVAILABLE";
                return;
            }

            res["snapshot_after"] = snap;
        }

        private Dictionary<string, int> CapturePromotedTrayIcons()
        {
            if (_uia2 == IntPtr.Zero) return null;
            IntPtr trayHwnd = NativeMethods.FindWindowW("Shell_TrayWnd", null);
            if (trayHwnd == IntPtr.Zero) return null;

            IntPtr trayEl = IntPtr.Zero;
            IntPtr cond = IntPtr.Zero;
            IntPtr arr = IntPtr.Zero;
            try
            {
                trayEl = UiaCom.ElementFromHandle(_uia2, trayHwnd);
                if (trayEl == IntPtr.Zero) return null;
                cond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_AutomationIdPropertyId, "NotifyItemIcon");
                if (cond == IntPtr.Zero) return null;
                arr = UiaCom.ElementFindAll(trayEl, UiaCom.TreeScope_Descendants, cond);
                Dictionary<string, int> counts = new Dictionary<string, int>(StringComparer.Ordinal);
                if (arr != IntPtr.Zero)
                {
                    int len = UiaCom.GetArrayLength(arr);
                    for (int i = 0; i < len; i++)
                    {
                        IntPtr item = UiaCom.GetArrayElement(arr, i);
                        if (item != IntPtr.Zero)
                        {
                            try
                            {
                                string name = (UiaCom.GetElementName(item) ?? "").Trim();
                                if (name.Length > 0)
                                {
                                    int cur;
                                    counts.TryGetValue(name, out cur);
                                    counts[name] = cur + 1;
                                }
                            }
                            finally
                            {
                                UiaCom.SafeRelease(ref item);
                            }
                        }
                    }
                }
                return counts;
            }
            catch
            {
                return null;
            }
            finally
            {
                UiaCom.SafeRelease(ref arr);
                UiaCom.SafeRelease(ref cond);
                UiaCom.SafeRelease(ref trayEl);
            }
        }

        private static string FindNewPromotedTrayIcon(Dictionary<string, int> beforeIcons, Dictionary<string, int> afterIcons)
        {
            if (beforeIcons == null || afterIcons == null) return null;
            foreach (KeyValuePair<string, int> kv in afterIcons)
            {
                int prevCount;
                beforeIcons.TryGetValue(kv.Key, out prevCount);
                if (kv.Value > prevCount)
                {
                    return kv.Key;
                }
            }
            return null;
        }

        private int CountHiddenAndMessageWindowsForPids(HashSet<uint> targetPids)
        {
            if (targetPids == null || targetPids.Count == 0) return 0;
            int count = 0;
            try
            {
                EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                {
                    if (hWnd == IntPtr.Zero || NativeMethods.IsWindowVisible(hWnd))
                    {
                        return true;
                    }
                    uint wPid = 0;
                    NativeMethods.GetWindowThreadProcessId(hWnd, out wPid);
                    if (targetPids.Contains(wPid))
                    {
                        count++;
                    }
                    return true;
                });
            }
            catch { }

            try
            {
                IntPtr cur = IntPtr.Zero;
                int guard = 0;
                while (guard < 4096)
                {
                    guard++;
                    cur = NativeMethods.FindWindowExW(NativeMethods.HWND_MESSAGE, cur, null, null);
                    if (cur == IntPtr.Zero) break;
                    uint wPid = 0;
                    NativeMethods.GetWindowThreadProcessId(cur, out wPid);
                    if (targetPids.Contains(wPid))
                    {
                        count++;
                    }
                }
            }
            catch { }

            return count;
        }

        private Dictionary<string, object> ExecuteLaunchApp(Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            IntPtr userFgBefore = NativeMethods.GetForegroundWindow();
            FocusTelemetryState before = CaptureTelemetryState(IntPtr.Zero);
            string command = GetStringParam(p, "command", GetStringParam(p, "executable", GetStringParam(p, "app", ""))).Trim();
            string argsStr = ExtractLaunchArgsString(p);
            string waitTitleContains = GetStringParam(p, "wait_title_contains", GetStringParam(p, "title_contains", "")).Trim();
            int waitTimeoutMs = Math.Max(200, Math.Min(30000, GetIntParam(p, "wait_timeout_ms", 5000)));
            bool hasExplicitReuse = p != null && p.ContainsKey("reuse_existing") && p["reuse_existing"] != null;
            bool reuseExisting = GetBoolParam(p, "reuse_existing", true);
            bool background = GetBoolParam(p, "background", true);
            bool snapshotAfter = GetBoolParam(p, "snapshot_after", !inBatch);
            bool excludeHarness = GetExcludeHarnessParam(p, true);

            if (!background && _focusTelemetry != null)
            {
                _focusTelemetry.ClearLaunchBackgroundGuard();
            }

            if (command.Length == 0)
            {
                sw.Stop();
                Dictionary<string, object> err = new Dictionary<string, object>();
                err["ok"] = false;
                err["action"] = "launch_app";
                err["error_code"] = "INVALID_LAUNCH_PARAMS";
                err["error"] = "launch_app requires 'command' (or 'executable') parameter.";
                err["recovery_hint"] = "Specifica 'command' (o 'executable') per avviare l'applicazione.";
                err["duration_ms"] = sw.ElapsedMilliseconds;
                err["focus_stolen"] = false;
                return err;
            }

            try
            {
                string unquotedCmd = command.Trim('"').Trim();
                if (unquotedCmd.Length > 0 && Directory.Exists(unquotedCmd))
                {
                    string dirNorm = unquotedCmd;
                    if (dirNorm.Length > 3)
                    {
                        dirNorm = dirNorm.TrimEnd('\\', '/');
                    }
                    else if (dirNorm.Length == 2 && dirNorm[1] == ':')
                    {
                        dirNorm = dirNorm + "\\";
                    }
                    argsStr = "\"" + dirNorm + "\"";
                    command = "explorer.exe";
                }
            }
            catch { }

            if (argsStr.Length > 0 && !(hasExplicitReuse && reuseExisting))
            {
                reuseExisting = false;
            }

            string procBaseName = command;
            try
            {
                string fileNameOnly = Path.GetFileName(command.Trim('"'));
                if (!string.IsNullOrEmpty(fileNameOnly))
                {
                    procBaseName = fileNameOnly.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)
                        ? fileNameOnly.Substring(0, fileNameOnly.Length - 4)
                        : fileNameOnly;
                }
            }
            catch { }

            bool isExplorerLaunch = string.Equals(procBaseName, "explorer", StringComparison.OrdinalIgnoreCase);
            string explorerFolderHint = isExplorerLaunch ? ExtractExplorerFolderHint(argsStr) : "";
            bool allowHeadlessDetection = !inBatch && string.IsNullOrEmpty(waitTitleContains) && !isExplorerLaunch;
            Dictionary<string, int> beforeTrayIcons = allowHeadlessDetection ? CapturePromotedTrayIcons() : null;

            if (reuseExisting)
            {
                IntPtr existingHwnd = FindVisibleWindowForLaunch(waitTitleContains, procBaseName, 0, null, excludeHarness);
                if (existingHwnd != IntPtr.Zero)
                {
                    if (!background)
                    {
                        if (NativeMethods.IsIconic(existingHwnd))
                        {
                            NativeMethods.ShowWindowAsync(existingHwnd, NativeMethods.SW_RESTORE);
                            Thread.Sleep(60);
                        }
                        NativeMethods.RestoreForegroundWindowSafe(existingHwnd, true);
                    }
                    Dictionary<string, object> reuseRes = new Dictionary<string, object>();
                    reuseRes["ok"] = true;
                    reuseRes["action"] = "launch_app";
                    reuseRes["reused"] = true;
                    reuseRes["background"] = background;
                    reuseRes["hwnd"] = FormatHwnd(existingHwnd);
                    reuseRes["window"] = BuildWindowBriefDict(existingHwnd);
                    Dictionary<string, object> existingContentState = InspectWindowPreexistingContent(existingHwnd);
                    if (existingContentState != null)
                    {
                        reuseRes["window_content_state"] = existingContentState;
                    }
                    if (snapshotAfter)
                    {
                        AttachLaunchAppSnapshotIfAvailable(reuseRes, p, existingHwnd);
                    }
                    sw.Stop();
                    AttachAntiHallucinationTelemetry(reuseRes, "LaunchApp_ReusedExisting", sw.ElapsedMilliseconds, existingHwnd, before);
                    return reuseRes;
                }
            }

            HashSet<long> beforeHwnds = new HashSet<long>();
            HashSet<IntPtr> beforeExplorerHwnds = isExplorerLaunch ? new HashSet<IntPtr>() : null;
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (NativeMethods.IsWindowVisible(hWnd))
                {
                    beforeHwnds.Add(hWnd.ToInt64());
                    if (beforeExplorerHwnds != null && IsExplorerFolderWindowClass(NativeMethods.GetWindowClass(hWnd)))
                    {
                        beforeExplorerHwnds.Add(hWnd);
                    }
                }
                return true;
            });

            if (background && _focusTelemetry != null && userFgBefore != IntPtr.Zero)
            {
                _focusTelemetry.RegisterLaunchBackgroundGuard(0, procBaseName, userFgBefore, 35000);
            }

            string resolvedCommand = NativeMethods.TryResolveAppPath(command) ?? command;
            string launchMethod = "CreateProcessW";
            int startedPid = 0;
            IntPtr hStartedProcess = IntPtr.Zero;
            try
            {
                short showCmd = background ? (short)NativeMethods.SW_SHOWNOACTIVATE : (short)NativeMethods.SW_SHOWNORMAL;
                if (!NativeMethods.TryCreateProcessOnInteractiveDesktop(resolvedCommand, argsStr, out startedPid, out hStartedProcess, showCmd))
                {
                    if (NativeMethods.TryShellExecuteNoActivate(resolvedCommand, argsStr, showCmd, out startedPid, out hStartedProcess))
                    {
                        launchMethod = "ShellExecuteExW";
                    }
                    else
                    {
                        launchMethod = "ProcessStart_Fallback";
                        ProcessStartInfo psi = new ProcessStartInfo();
                        psi.FileName = resolvedCommand;
                        if (argsStr.Length > 0)
                        {
                            psi.Arguments = argsStr;
                        }
                        psi.UseShellExecute = true;
                        Process started = Process.Start(psi);
                        if (started != null)
                        {
                            try { startedPid = started.Id; } catch { }
                        }
                    }
                    if (background &&
                        userFgBefore != IntPtr.Zero &&
                        NativeMethods.IsWindow(userFgBefore) &&
                        !NativeMethods.IsForegroundMatchingWindow(NativeMethods.GetForegroundWindow(), userFgBefore))
                    {
                        NativeMethods.RestoreForegroundWindowSafe(userFgBefore, true);
                    }
                }
            }
            catch (Exception ex)
            {
                if (background && _focusTelemetry != null)
                {
                    _focusTelemetry.ClearLaunchBackgroundGuard();
                }
                sw.Stop();
                Dictionary<string, object> startErr = new Dictionary<string, object>();
                startErr["ok"] = false;
                startErr["action"] = "launch_app";
                startErr["reused"] = false;
                startErr["error_code"] = "LAUNCH_APP_FAILED";
                startErr["error"] = "Failed to launch '" + command + "': " + ex.Message;
                startErr["recovery_hint"] = "Avvio fallito: verifica il percorso/nome eseguibile e riprova.";
                AttachAntiHallucinationTelemetry(startErr, "LaunchApp_StartFailed", sw.ElapsedMilliseconds, IntPtr.Zero, before);
                return startErr;
            }

            if (background && _focusTelemetry != null && startedPid > 0)
            {
                _focusTelemetry.UpdateLaunchBackgroundGuardPid((uint)startedPid);
            }

            IntPtr foundHwnd = IntPtr.Zero;
            Stopwatch pollSw = Stopwatch.StartNew();
            string effectiveExplorerTitleHint = !string.IsNullOrEmpty(waitTitleContains) ? waitTitleContains : explorerFolderHint;
            bool hasPrevProbe = false;
            NativeMethods.ProcessLaunchProbe prevProbe = new NativeMethods.ProcessLaunchProbe();
            HashSet<uint> lastTreePids = null;
            int trayQuiescentTicks = 0;
            int bgQuiescentTicks = 0;
            string detectedHeadlessMode = "";
            string detectedTrayIconName = null;
            int detectedHiddenWinCount = 0;
            int detectedChildCount = 0;
            bool crashedFastFail = false;
            uint crashedExitCode = 0;

            while (pollSw.ElapsedMilliseconds < waitTimeoutMs)
            {
                if (IsPanicStopRequested())
                {
                    if (background && _focusTelemetry != null)
                    {
                        _focusTelemetry.ClearLaunchBackgroundGuard();
                    }
                    sw.Stop();
                    return BuildAbortedResponse("launch_app", IntPtr.Zero, before, sw.ElapsedMilliseconds);
                }
                if (isExplorerLaunch)
                {
                    foundHwnd = FindVisibleExplorerWindow(beforeExplorerHwnds, effectiveExplorerTitleHint, excludeHarness);
                }
                else
                {
                    foundHwnd = FindVisibleWindowForLaunch(waitTitleContains, procBaseName, startedPid, beforeHwnds, excludeHarness, lastTreePids);
                }
                if (foundHwnd != IntPtr.Zero)
                {
                    break;
                }

                if (allowHeadlessDetection && startedPid > 0)
                {
                    NativeMethods.ProcessLaunchProbe curProbe = NativeMethods.ProbeProcessLaunchState(startedPid, hStartedProcess);
                    lastTreePids = curProbe.TreePids;
                    if (!curProbe.IsAlive)
                    {
                        trayQuiescentTicks = 0;
                        bgQuiescentTicks = 0;
                        if (curProbe.ExitCode != 0 && curProbe.ChildCount == 0 && pollSw.ElapsedMilliseconds >= 400)
                        {
                            crashedFastFail = true;
                            crashedExitCode = curProbe.ExitCode;
                            break;
                        }
                    }
                    else
                    {
                        if (hasPrevProbe)
                        {
                            long deltaCpuMs = Math.Max(0L, curProbe.TreeCpuMs - prevProbe.TreeCpuMs);
                            ulong deltaIoBytes = curProbe.TreeIoBytes >= prevProbe.TreeIoBytes
                                ? (curProbe.TreeIoBytes - prevProbe.TreeIoBytes)
                                : 0UL;
                            bool sameGuiObjs = curProbe.TreeUserObjects == prevProbe.TreeUserObjects &&
                                               curProbe.TreeGdiObjects == prevProbe.TreeGdiObjects;
                            bool sameChildren = curProbe.ChildCount == prevProbe.ChildCount;
                            bool sameThreads = curProbe.TreeThreadCount == prevProbe.TreeThreadCount;

                            // Path 1: Promoted Tray Daemon (Shell_TrayWnd NotifyItemIcon diff + AllTreeIdle + quiescence)
                            if (curProbe.AllTreeIdle &&
                                deltaCpuMs <= 15 &&
                                deltaIoBytes <= 32768UL &&
                                sameGuiObjs &&
                                sameChildren)
                            {
                                trayQuiescentTicks++;
                            }
                            else
                            {
                                trayQuiescentTicks = 0;
                            }

                            if (trayQuiescentTicks >= 2 && pollSw.ElapsedMilliseconds >= 450 && beforeTrayIcons != null)
                            {
                                Dictionary<string, int> afterTrayIcons = CapturePromotedTrayIcons();
                                string newTray = FindNewPromotedTrayIcon(beforeTrayIcons, afterTrayIcons);
                                if (!string.IsNullOrEmpty(newTray))
                                {
                                    detectedHeadlessMode = "tray_daemon";
                                    detectedTrayIconName = newTray;
                                    detectedChildCount = curProbe.ChildCount;
                                    break;
                                }
                            }

                            // Path 2: Overflow-Tray or Pure Background Daemon (supports wrapper->daemon trees ChildCount <= 2, strict tree quiescence >= 900ms)
                            if (curProbe.ChildCount <= 2 &&
                                curProbe.AllTreeIdle &&
                                deltaCpuMs <= 10 &&
                                deltaIoBytes <= 16384UL &&
                                sameGuiObjs &&
                                sameChildren &&
                                sameThreads)
                            {
                                bgQuiescentTicks++;
                            }
                            else
                            {
                                bgQuiescentTicks = 0;
                            }

                            if (bgQuiescentTicks >= 4 && pollSw.ElapsedMilliseconds >= 900)
                            {
                                int hCount = CountHiddenAndMessageWindowsForPids(curProbe.TreePids);
                                if (curProbe.AllPureNonGui || hCount >= 1)
                                {
                                    detectedHeadlessMode = "background_daemon";
                                    detectedHiddenWinCount = hCount;
                                    detectedChildCount = curProbe.ChildCount;
                                    break;
                                }
                            }
                        }
                        prevProbe = curProbe;
                        hasPrevProbe = true;
                    }
                }

                Thread.Sleep(100);
            }
            if (hStartedProcess != IntPtr.Zero)
            {
                try { NativeMethods.CloseHandle(hStartedProcess); } catch { }
                hStartedProcess = IntPtr.Zero;
            }
            if (foundHwnd == IntPtr.Zero)
            {
                foundHwnd = FindVisibleWindowForLaunch(waitTitleContains, procBaseName, startedPid, null, excludeHarness, lastTreePids);
            }

            sw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["action"] = "launch_app";
            res["reused"] = false;
            if (foundHwnd != IntPtr.Zero)
            {
                if (snapshotAfter)
                {
                    NativeMethods.RECT prevRect;
                    bool hasPrevRect = NativeMethods.GetWindowRect(foundHwnd, out prevRect);
                    Stopwatch stabSw = Stopwatch.StartNew();
                    while (stabSw.ElapsedMilliseconds < 360 && NativeMethods.IsWindow(foundHwnd))
                    {
                        Thread.Sleep(120);
                        NativeMethods.RECT curRect;
                        if (NativeMethods.GetWindowRect(foundHwnd, out curRect))
                        {
                            if (hasPrevRect &&
                                curRect.Left == prevRect.Left &&
                                curRect.Top == prevRect.Top &&
                                curRect.Right == prevRect.Right &&
                                curRect.Bottom == prevRect.Bottom)
                            {
                                break;
                            }
                            prevRect = curRect;
                            hasPrevRect = true;
                        }
                    }
                    if (!NativeMethods.IsWindow(foundHwnd) || !NativeMethods.IsWindowVisible(foundHwnd))
                    {
                        IntPtr replacementHwnd = isExplorerLaunch
                            ? FindVisibleExplorerWindow(beforeExplorerHwnds, effectiveExplorerTitleHint, excludeHarness)
                            : FindVisibleWindowForLaunch(waitTitleContains, procBaseName, startedPid, null, excludeHarness);
                        if (replacementHwnd != IntPtr.Zero)
                        {
                            foundHwnd = replacementHwnd;
                        }
                    }
                }
                if (background)
                {
                    if (foundHwnd != userFgBefore && NativeMethods.IsWindow(foundHwnd))
                    {
                        NativeMethods.DemoteWindowToBottomAsync(foundHwnd);
                    }
                    uint foundPid = 0;
                    string foundProcBaseName = "";
                    if (NativeMethods.IsWindow(foundHwnd))
                    {
                        NativeMethods.GetWindowThreadProcessId(foundHwnd, out foundPid);
                        if (foundPid != 0)
                        {
                            string foundExePath = NativeMethods.QueryProcessExePath(foundPid);
                            if (!string.IsNullOrEmpty(foundExePath))
                            {
                                try
                                {
                                    foundProcBaseName = Path.GetFileNameWithoutExtension(foundExePath) ?? "";
                                }
                                catch
                                {
                                    foundProcBaseName = "";
                                }
                            }
                        }
                    }
                    if (!string.IsNullOrEmpty(foundProcBaseName))
                    {
                        UpdateActiveAppLabel(foundProcBaseName);
                    }
                    uint demotePid = (uint)Math.Max(0, startedPid);
                    if (foundPid != 0 || demotePid != 0)
                    {
                        EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                        {
                            if (hWnd == IntPtr.Zero || hWnd == userFgBefore || !NativeMethods.IsWindowVisible(hWnd))
                            {
                                return true;
                            }
                            uint wPid = 0;
                            NativeMethods.GetWindowThreadProcessId(hWnd, out wPid);
                            if ((foundPid != 0 && wPid == foundPid) || (demotePid != 0 && wPid == demotePid))
                            {
                                NativeMethods.DemoteWindowToBottomAsync(hWnd);
                            }
                            return true;
                        });
                    }
                    if (_focusTelemetry != null && userFgBefore != IntPtr.Zero)
                    {
                        _focusTelemetry.RegisterLaunchBackgroundGuard(
                            foundPid != 0 ? foundPid : demotePid,
                            !string.IsNullOrEmpty(foundProcBaseName) ? foundProcBaseName : procBaseName,
                            userFgBefore,
                            35000);
                    }
                    if (userFgBefore != IntPtr.Zero &&
                        NativeMethods.IsWindow(userFgBefore) &&
                        !NativeMethods.IsForegroundMatchingWindow(NativeMethods.GetForegroundWindow(), userFgBefore))
                    {
                        NativeMethods.RestoreForegroundWindowSafe(userFgBefore, true);
                    }
                }
                else if (NativeMethods.IsWindow(foundHwnd))
                {
                    uint fgFoundPid = 0;
                    NativeMethods.GetWindowThreadProcessId(foundHwnd, out fgFoundPid);
                    if (fgFoundPid != 0)
                    {
                        string fgExePath = NativeMethods.QueryProcessExePath(fgFoundPid);
                        if (!string.IsNullOrEmpty(fgExePath))
                        {
                            try
                            {
                                string fgProcBase = Path.GetFileNameWithoutExtension(fgExePath) ?? "";
                                if (!string.IsNullOrEmpty(fgProcBase)) UpdateActiveAppLabel(fgProcBase);
                            }
                            catch { }
                        }
                    }
                    if (NativeMethods.IsIconic(foundHwnd))
                    {
                        NativeMethods.ShowWindowAsync(foundHwnd, NativeMethods.SW_RESTORE);
                        Thread.Sleep(60);
                    }
                    if (!NativeMethods.IsForegroundMatchingWindow(NativeMethods.GetForegroundWindow(), foundHwnd))
                    {
                        NativeMethods.RestoreForegroundWindowSafe(foundHwnd, true);
                    }
                }
                res["ok"] = true;
                res["background"] = background;
                res["launch_method"] = launchMethod;
                if (startedPid > 0)
                {
                    res["pid"] = startedPid;
                }
                res["hwnd"] = FormatHwnd(foundHwnd);
                res["window"] = BuildWindowBriefDict(foundHwnd);
                Dictionary<string, object> launchContentState = InspectWindowPreexistingContent(foundHwnd);
                if (launchContentState != null)
                {
                    res["window_content_state"] = launchContentState;
                }
                if (snapshotAfter)
                {
                    AttachLaunchAppSnapshotIfAvailable(res, p, foundHwnd);
                }
                AttachAntiHallucinationTelemetry(res, "LaunchApp_Started_" + launchMethod, sw.ElapsedMilliseconds, foundHwnd, before);
            }
            else if (!string.IsNullOrEmpty(detectedHeadlessMode))
            {
                if (background && _focusTelemetry != null)
                {
                    _focusTelemetry.ClearLaunchBackgroundGuard();
                }
                res["ok"] = true;
                res["launch_method"] = launchMethod;
                res["launch_mode"] = detectedHeadlessMode;
                res["has_visible_window"] = false;
                if (startedPid > 0)
                {
                    res["pid"] = startedPid;
                }
                if (!string.IsNullOrEmpty(detectedTrayIconName))
                {
                    res["tray_icon"] = detectedTrayIconName;
                }
                if (detectedHiddenWinCount > 0)
                {
                    res["hidden_window_count"] = detectedHiddenWinCount;
                }
                if (detectedChildCount > 0)
                {
                    res["child_count"] = detectedChildCount;
                }
                if (snapshotAfter)
                {
                    res["snapshot_skipped_reason"] = "HEADLESS_OR_TRAY_PROCESS";
                }
                string headlessMethod = (detectedHeadlessMode == "tray_daemon" ? "LaunchApp_TrayDaemon_" : "LaunchApp_BackgroundDaemon_") + launchMethod;
                AttachAntiHallucinationTelemetry(res, headlessMethod, sw.ElapsedMilliseconds, IntPtr.Zero, before);
            }
            else if (crashedFastFail)
            {
                if (background && _focusTelemetry != null)
                {
                    _focusTelemetry.ClearLaunchBackgroundGuard();
                }
                res["ok"] = false;
                res["launch_method"] = launchMethod;
                if (startedPid > 0)
                {
                    res["pid"] = startedPid;
                }
                res["exit_code"] = (int)crashedExitCode;
                res["error_code"] = "LAUNCH_APP_EXITED";
                res["error"] = "Launched '" + command + "' (pid " + startedPid.ToString(CultureInfo.InvariantCulture) + ") but process exited with code " + crashedExitCode.ToString(CultureInfo.InvariantCulture) + " before opening any window.";
                res["recovery_hint"] = "Il processo avviato è terminato subito con codice di uscita diverso da 0: verifica percorso script, argomenti o errori di runtime.";
                AttachAntiHallucinationTelemetry(res, "LaunchApp_Exited_" + launchMethod, sw.ElapsedMilliseconds, IntPtr.Zero, before);
            }
            else
            {
                if (background)
                {
                    if (startedPid > 0)
                    {
                        uint demotePid = (uint)startedPid;
                        EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                        {
                            if (hWnd == IntPtr.Zero || hWnd == userFgBefore || !NativeMethods.IsWindowVisible(hWnd))
                            {
                                return true;
                            }
                            uint wPid = 0;
                            NativeMethods.GetWindowThreadProcessId(hWnd, out wPid);
                            if (wPid == demotePid)
                            {
                                NativeMethods.DemoteWindowToBottomAsync(hWnd);
                            }
                            return true;
                        });
                    }
                    if (userFgBefore != IntPtr.Zero &&
                        NativeMethods.IsWindow(userFgBefore) &&
                        NativeMethods.GetForegroundWindow() != userFgBefore)
                    {
                        NativeMethods.RestoreForegroundWindowSafe(userFgBefore);
                    }
                }
                res["ok"] = false;
                res["launch_method"] = launchMethod;
                if (startedPid > 0)
                {
                    res["pid"] = startedPid;
                }
                res["error_code"] = "LAUNCH_APP_TIMEOUT";
                res["error"] = "Launched '" + command + "' but no matching visible window appeared within " + waitTimeoutMs.ToString(CultureInfo.InvariantCulture) + "ms.";
                res["recovery_hint"] = "Finestra dell'app avviata non comparsa nel timeout: verifica con cu_observe o aumenta wait_timeout_ms.";
                AttachAntiHallucinationTelemetry(res, "LaunchApp_Timeout_" + launchMethod, sw.ElapsedMilliseconds, IntPtr.Zero, before);
            }
            return res;
        }

        private string FindSimilarRefInCache(string staleRefId, IntPtr hwnd)
        {
            if (string.IsNullOrEmpty(staleRefId) || _refLookup == null || _refLookup.Count == 0)
            {
                return null;
            }
            int colonIdx = staleRefId.IndexOf(':');
            string suffix = (colonIdx >= 0 && colonIdx + 1 < staleRefId.Length)
                ? staleRefId.Substring(colonIdx + 1).Trim()
                : staleRefId.Trim();
            if (suffix.Length < 2)
            {
                return null;
            }

            string bestExactSuffix = null;
            string bestPartial = null;
            foreach (KeyValuePair<string, CachedElementEntry> kv in _refLookup)
            {
                CachedElementEntry entry = kv.Value;
                if (entry == null) continue;
                if (hwnd != IntPtr.Zero && entry.WindowHwnd != hwnd) continue;

                string candidateRef = !string.IsNullOrEmpty(entry.RefId) ? entry.RefId : kv.Key;
                if (string.IsNullOrEmpty(candidateRef)) continue;

                int cIdx = candidateRef.IndexOf(':');
                string candSuffix = (cIdx >= 0 && cIdx + 1 < candidateRef.Length)
                    ? candidateRef.Substring(cIdx + 1)
                    : candidateRef;

                if (string.Equals(candSuffix, suffix, StringComparison.OrdinalIgnoreCase))
                {
                    bestExactSuffix = candidateRef;
                }
                else if (bestPartial == null &&
                         (candSuffix.IndexOf(suffix, StringComparison.OrdinalIgnoreCase) >= 0 ||
                          (!string.IsNullOrEmpty(entry.Name) && entry.Name.IndexOf(suffix, StringComparison.OrdinalIgnoreCase) >= 0)))
                {
                    bestPartial = candidateRef;
                }
            }

            return !string.IsNullOrEmpty(bestExactSuffix) ? bestExactSuffix : bestPartial;
        }

        private string BuildStaleRefRecoveryHint(string staleRefId, IntPtr hwnd)
        {
            string similarRef = FindSimilarRefInCache(staleRefId, hwnd);
            if (!string.IsNullOrEmpty(similarRef))
            {
                return "Ref scaduto o non trovato (simile in cache: '" + similarRef + "'): esegui cu_inspect(mode:'snapshot', diff:false) per aggiornare i ref.";
            }
            return "Ref scaduto o non trovato: esegui cu_inspect(mode:'snapshot', diff:false) per aggiornare i ref.";
        }

        private Dictionary<string, object> BuildStructuredActionError(
            string actionName,
            string errorCode,
            string errorMessage,
            string recoveryHint,
            IntPtr targetWindowHwnd,
            FocusTelemetryState before,
            bool inBatch,
            Stopwatch sw)
        {
            if (sw != null) sw.Stop();
            long elapsedMs = sw != null ? sw.ElapsedMilliseconds : 0L;
            Dictionary<string, object> errRes = new Dictionary<string, object>();
            errRes["ok"] = false;
            errRes["action"] = actionName ?? "";
            errRes["error_code"] = errorCode ?? "ACTION_FAILED";
            errRes["error"] = errorMessage ?? "Action failed.";
            if ((string.Equals(errorCode, "INVALID_HWND", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(errorCode, "WINDOW_NOT_FOUND", StringComparison.OrdinalIgnoreCase)) &&
                targetWindowHwnd != IntPtr.Zero &&
                IsKnownUwpOrRecentlyMinimizedHwnd(targetWindowHwnd))
            {
                string uwpNote = " Nota UWP: le finestre UWP (ApplicationFrameWindow) minimizzate/sospese possono invalidare o cambiare HWND; usa cu_observe o cu_run(action:'launch_app') per riagganciarle.";
                recoveryHint = string.IsNullOrEmpty(recoveryHint) ? uwpNote.Trim() : (recoveryHint + uwpNote);
            }
            if (!string.IsNullOrEmpty(recoveryHint))
            {
                errRes["recovery_hint"] = recoveryHint;
            }
            if (targetWindowHwnd != IntPtr.Zero)
            {
                errRes["hwnd"] = FormatHwnd(targetWindowHwnd);
            }
            if (string.Equals(errorCode, "WINDOW_NOT_FOUND", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(errorCode, "INVALID_HWND", StringComparison.OrdinalIgnoreCase))
            {
                List<Dictionary<string, object>> availWins = BuildTopAvailableWindows(5);
                if (availWins != null && availWins.Count > 0)
                {
                    errRes["available_windows"] = availWins;
                }
            }
            if (inBatch || before == null)
            {
                errRes["method_used"] = errorCode ?? "ACTION_FAILED";
                errRes["duration_ms"] = elapsedMs;
                errRes["focus_stolen"] = false;
            }
            else
            {
                AttachAntiHallucinationTelemetry(errRes, errorCode ?? "ACTION_FAILED", elapsedMs, targetWindowHwnd, before);
            }
            return errRes;
        }

        private Dictionary<string, object> BuildExpectFailedResponse(
            IntPtr targetWindowHwnd,
            string expectedDesc,
            string actualDesc,
            FocusTelemetryState before,
            bool inBatch,
            Stopwatch sw,
            Dictionary<string, object> p = null)
        {
            if (sw != null) sw.Stop();
            long elapsedMs = sw != null ? sw.ElapsedMilliseconds : 0L;
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            res["action"] = "expect";
            res["matched"] = false;
            res["error_code"] = "EXPECT_FAILED";
            res["expected"] = expectedDesc ?? "";
            res["actual"] = actualDesc ?? "";
            res["error"] = "Precondition failed: expected " + (expectedDesc ?? "") + ", actual " + (actualDesc ?? "") + ".";
            res["recovery_hint"] = "Precondizione fallita: esegui cu_inspect(mode:'snapshot', diff:false) per verificare lo stato reale prima di procedere.";
            if (targetWindowHwnd != IntPtr.Zero)
            {
                res["hwnd"] = FormatHwnd(targetWindowHwnd);
            }
            string reqSel = p != null
                ? GetStringParam(p, "target_name_contains", GetStringParam(p, "name_contains", GetStringParam(p, "name", GetStringParam(p, "contains", GetStepOrReqRefId(p))))).Trim()
                : "";
            string reqRole = p != null ? GetStringParam(p, "target_role", GetStringParam(p, "control_type", "")).Trim() : "";
            string reqAutoId = p != null ? GetStringParam(p, "automation_id", "").Trim() : "";
            res["reality_snapshot"] = BuildCompactRealitySnapshot(
                targetWindowHwnd,
                reqSel,
                reqRole,
                reqAutoId,
                true,
                targetWindowHwnd == IntPtr.Zero);
            if (inBatch || before == null)
            {
                res["method_used"] = "UIA_Expect_Failed";
                res["duration_ms"] = elapsedMs;
                res["focus_stolen"] = false;
            }
            else
            {
                AttachAntiHallucinationTelemetry(res, "UIA_Expect_Failed", elapsedMs, targetWindowHwnd, before);
            }
            return res;
        }

        private bool FindMatchingElementWithOr(
            IntPtr targetWindowHwnd,
            Dictionary<string, object> p,
            bool requireVisible,
            bool requireEnabled,
            out IntPtr matchedEl,
            out string matchedName,
            out string matchedRole)
        {
            matchedEl = IntPtr.Zero;
            matchedName = "";
            matchedRole = "";
            if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd) || p == null)
            {
                return false;
            }

            string wantRole = GetStringParam(p, "target_role", "").Trim();
            string wantControlType = GetStringParam(p, "control_type", "").Trim();
            string wantAutoId = GetStringParam(p, "automation_id", "").Trim();
            string wantName = GetStringParam(p, "name", "").Trim();
            string wantContains = GetStringParam(p, "contains", "").Trim();
            string rawNameContains = GetStringParam(p, "target_name_contains", GetStringParam(p, "name_contains", "")).Trim();

            List<string> orTerms = new List<string>();
            if (rawNameContains.Length > 0)
            {
                string[] parts = rawNameContains.Split('|');
                for (int i = 0; i < parts.Length; i++)
                {
                    string term = parts[i].Trim();
                    if (term.Length > 0)
                    {
                        orTerms.Add(term);
                    }
                }
            }

            if (orTerms.Count == 0)
            {
                Dictionary<string, object> q = new Dictionary<string, object>();
                if (wantRole.Length > 0) q["target_role"] = wantRole;
                if (wantControlType.Length > 0) q["control_type"] = wantControlType;
                if (wantAutoId.Length > 0) q["automation_id"] = wantAutoId;
                if (wantName.Length > 0) q["name"] = wantName;
                if (wantContains.Length > 0) q["contains"] = wantContains;

                IntPtr cand = FindSingleElementBySelectors(targetWindowHwnd, q);
                if (cand != IntPtr.Zero)
                {
                    bool visOk = !requireVisible || !UiaCom.GetElementIsOffscreen(cand);
                    bool enOk = !requireEnabled || UiaCom.GetElementIsEnabled(cand);
                    if (visOk && enOk)
                    {
                        matchedEl = cand;
                        matchedName = UiaCom.GetElementName(cand) ?? "";
                        matchedRole = UiaCom.ControlTypeIdToRole(UiaCom.GetElementControlType(cand)) ?? "";
                        return true;
                    }
                    UiaCom.SafeRelease(ref cand);
                }
                return false;
            }

            for (int ti = 0; ti < orTerms.Count; ti++)
            {
                Dictionary<string, object> q = new Dictionary<string, object>();
                if (wantRole.Length > 0) q["target_role"] = wantRole;
                if (wantControlType.Length > 0) q["control_type"] = wantControlType;
                if (wantAutoId.Length > 0) q["automation_id"] = wantAutoId;
                if (wantName.Length > 0) q["name"] = wantName;
                q["target_name_contains"] = orTerms[ti];

                IntPtr cand = FindSingleElementBySelectors(targetWindowHwnd, q);
                if (cand != IntPtr.Zero)
                {
                    bool visOk = !requireVisible || !UiaCom.GetElementIsOffscreen(cand);
                    bool enOk = !requireEnabled || UiaCom.GetElementIsEnabled(cand);
                    if (visOk && enOk)
                    {
                        matchedEl = cand;
                        matchedName = UiaCom.GetElementName(cand) ?? "";
                        matchedRole = UiaCom.ControlTypeIdToRole(UiaCom.GetElementControlType(cand)) ?? "";
                        return true;
                    }
                    UiaCom.SafeRelease(ref cand);
                }
            }
            return false;
        }

        private Dictionary<string, object> ExecuteExpect(Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            string refId = GetStepOrReqRefId(p);
            bool hasExplicitHwnd = p != null && p.ContainsKey("hwnd") && p["hwnd"] != null && p["hwnd"].ToString().Trim().Length > 0;
            IntPtr targetWindowHwnd = IntPtr.Zero;
            CachedElementEntry cachedEntry = null;

            if (hasExplicitHwnd)
            {
                targetWindowHwnd = ParseHwndValue(p["hwnd"]);
            }
            else if (refId.Length > 0)
            {
                if (TryResolveRefEntry(refId, IntPtr.Zero, out cachedEntry) && cachedEntry != null && cachedEntry.WindowHwnd != IntPtr.Zero)
                {
                    targetWindowHwnd = cachedEntry.WindowHwnd;
                }
                else
                {
                    targetWindowHwnd = ResolveHwndFromRefId(refId);
                }
            }

            if (targetWindowHwnd == IntPtr.Zero && !hasExplicitHwnd && p != null)
            {
                Dictionary<string, object> winIdentity = new Dictionary<string, object>();
                if (p.ContainsKey("process") && p["process"] != null) winIdentity["process"] = p["process"];
                if (p.ContainsKey("target") && p["target"] != null) winIdentity["target"] = p["target"];
                if (p.ContainsKey("shell_target") && p["shell_target"] != null) winIdentity["shell_target"] = p["shell_target"];
                if (p.ContainsKey("_fallback_pid") && p["_fallback_pid"] != null) winIdentity["_fallback_pid"] = p["_fallback_pid"];
                if (winIdentity.Count > 0)
                {
                    targetWindowHwnd = ResolveWindowHwnd(winIdentity);
                }
            }

            FocusTelemetryState before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);

            string wantTitleContains = GetStringParam(p, "title_contains", "").Trim();
            string wantClassName = GetStringParam(p, "class_name", "").Trim();
            bool hasTitleCheck = wantTitleContains.Length > 0;
            bool hasClassCheck = wantClassName.Length > 0;

            string wantRole = GetStringParam(p, "target_role", "").Trim();
            string wantNameContains = GetStringParam(p, "target_name_contains", GetStringParam(p, "name_contains", "")).Trim();
            string wantAutoId = GetStringParam(p, "automation_id", "").Trim();
            string wantName = GetStringParam(p, "name", "").Trim();
            string wantType = GetStringParam(p, "control_type", "").Trim();
            string wantContains = GetStringParam(p, "contains", "").Trim();

            bool hasElementSelectors = refId.Length > 0 ||
                wantRole.Length > 0 || wantNameContains.Length > 0 || wantAutoId.Length > 0 ||
                wantName.Length > 0 || wantType.Length > 0 || wantContains.Length > 0;

            bool wantExists = GetBoolParam(p, "exists", true);
            bool hasValueContains = p != null && p.ContainsKey("value_contains") && p["value_contains"] != null && p["value_contains"].ToString().Length > 0;
            string wantValueContains = hasValueContains ? p["value_contains"].ToString() : "";
            bool hasEnabledCheck = p != null && p.ContainsKey("enabled") && p["enabled"] != null;
            bool wantEnabled = GetBoolParam(p, "enabled", true);

            if (!hasTitleCheck && !hasClassCheck && !hasElementSelectors)
            {
                return BuildExpectFailedResponse(
                    targetWindowHwnd,
                    "at least one condition (title_contains, class_name, ref, target_role, target_name_contains, automation_id)",
                    "no conditions specified",
                    before,
                    inBatch,
                    sw,
                    p);
            }

            if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd))
            {
                if (hasExplicitHwnd || targetWindowHwnd != IntPtr.Zero)
                {
                    Dictionary<string, object> invErr = BuildStructuredActionError(
                        "expect",
                        "INVALID_HWND",
                        "Target window is invalid or closed.",
                        "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                        targetWindowHwnd,
                        before,
                        inBatch,
                        sw);
                    invErr["reality_snapshot"] = BuildCompactRealitySnapshot(targetWindowHwnd, wantNameContains, wantRole, wantAutoId, false, true);
                    return invErr;
                }
                return BuildExpectFailedResponse(
                    IntPtr.Zero,
                    "valid target window",
                    "no target window resolved",
                    before,
                    inBatch,
                    sw,
                    p);
            }

            if (hasTitleCheck)
            {
                string actualTitle = NativeMethods.GetWindowTitle(targetWindowHwnd) ?? "";
                if (actualTitle.IndexOf(wantTitleContains, StringComparison.OrdinalIgnoreCase) < 0)
                {
                    return BuildExpectFailedResponse(
                        targetWindowHwnd,
                        "title_contains='" + wantTitleContains + "'",
                        "title='" + actualTitle + "'",
                        before,
                        inBatch,
                        sw,
                        p);
                }
            }

            if (hasClassCheck)
            {
                string actualClass = NativeMethods.GetWindowClass(targetWindowHwnd) ?? "";
                if (!string.Equals(actualClass, wantClassName, StringComparison.OrdinalIgnoreCase))
                {
                    return BuildExpectFailedResponse(
                        targetWindowHwnd,
                        "class_name='" + wantClassName + "'",
                        "class_name='" + actualClass + "'",
                        before,
                        inBatch,
                        sw,
                        p);
                }
            }

            string matchedName = "";
            string matchedRole = "";

            if (hasElementSelectors)
            {
                IntPtr el = IntPtr.Zero;
                bool releaseEl = false;

                if (refId.Length > 0)
                {
                    if (cachedEntry == null)
                    {
                        TryResolveRefEntry(refId, targetWindowHwnd, out cachedEntry);
                    }
                    if (cachedEntry != null && cachedEntry.ElementPtr != IntPtr.Zero)
                    {
                        el = cachedEntry.ElementPtr;
                        matchedName = !string.IsNullOrEmpty(cachedEntry.Name) ? cachedEntry.Name : (UiaCom.GetElementName(el) ?? "");
                        matchedRole = !string.IsNullOrEmpty(cachedEntry.Role) ? cachedEntry.Role : (UiaCom.ControlTypeIdToRole(UiaCom.GetElementControlType(el)) ?? "");
                    }
                }
                else
                {
                    if (FindMatchingElementWithOr(targetWindowHwnd, p, true, false, out el, out matchedName, out matchedRole))
                    {
                        releaseEl = true;
                    }
                }

                try
                {
                    List<string> selParts = new List<string>();
                    if (refId.Length > 0) selParts.Add("ref=" + refId);
                    if (wantRole.Length > 0) selParts.Add("role=" + wantRole);
                    if (wantNameContains.Length > 0) selParts.Add("name_contains='" + wantNameContains + "'");
                    if (wantAutoId.Length > 0) selParts.Add("automation_id='" + wantAutoId + "'");
                    if (wantName.Length > 0) selParts.Add("name='" + wantName + "'");
                    string selDesc = string.Join(", ", selParts.ToArray());

                    bool elPresent = (el != IntPtr.Zero) && (refId.Length > 0 ? (wantExists ? true : !UiaCom.GetElementIsOffscreen(el)) : !UiaCom.GetElementIsOffscreen(el));

                    if (!wantExists)
                    {
                        if (elPresent)
                        {
                            return BuildExpectFailedResponse(
                                targetWindowHwnd,
                                "exists=false (" + selDesc + ")",
                                "element present (name='" + matchedName + "', role='" + matchedRole + "')",
                                before,
                                inBatch,
                                sw,
                                p);
                        }
                    }
                    else
                    {
                        if (!elPresent)
                        {
                            return BuildExpectFailedResponse(
                                targetWindowHwnd,
                                "exists=true (" + selDesc + ")",
                                refId.Length > 0 ? "ref not found or expired" : "element not found",
                                before,
                                inBatch,
                                sw,
                                p);
                        }

                        if (hasEnabledCheck)
                        {
                            bool actualEnabled = UiaCom.GetElementIsEnabled(el);
                            if (actualEnabled != wantEnabled)
                            {
                                return BuildExpectFailedResponse(
                                    targetWindowHwnd,
                                    "enabled=" + (wantEnabled ? "true" : "false") + " (" + selDesc + ")",
                                    "enabled=" + (actualEnabled ? "true" : "false"),
                                    before,
                                    inBatch,
                                    sw,
                                    p);
                            }
                        }

                        if (hasValueContains)
                        {
                            string curVal = "";
                            TryUiaGetValue(el, out curVal);
                            string curName = UiaCom.GetElementName(el) ?? matchedName ?? "";
                            bool valMatch = (!string.IsNullOrEmpty(curVal) && curVal.IndexOf(wantValueContains, StringComparison.OrdinalIgnoreCase) >= 0) ||
                                            (!string.IsNullOrEmpty(curName) && curName.IndexOf(wantValueContains, StringComparison.OrdinalIgnoreCase) >= 0);
                            if (!valMatch)
                            {
                                return BuildExpectFailedResponse(
                                    targetWindowHwnd,
                                    "value_contains='" + wantValueContains + "'",
                                    "value='" + (curVal ?? "") + "', name='" + curName + "'",
                                    before,
                                    inBatch,
                                    sw,
                                    p);
                            }
                        }
                    }
                }
                finally
                {
                    if (releaseEl && el != IntPtr.Zero)
                    {
                        UiaCom.SafeRelease(ref el);
                    }
                }
            }

            sw.Stop();
            Dictionary<string, object> okRes = new Dictionary<string, object>();
            okRes["ok"] = true;
            okRes["action"] = "expect";
            okRes["matched"] = true;
            okRes["hwnd"] = FormatHwnd(targetWindowHwnd);
            if (!string.IsNullOrEmpty(matchedName)) okRes["matched_name"] = matchedName;
            if (!string.IsNullOrEmpty(matchedRole)) okRes["matched_role"] = matchedRole;
            if (inBatch)
            {
                okRes["method_used"] = "UIA_Expect";
                okRes["duration_ms"] = sw.ElapsedMilliseconds;
                okRes["focus_stolen"] = false;
            }
            else
            {
                AttachAntiHallucinationTelemetry(okRes, "UIA_Expect", sw.ElapsedMilliseconds, targetWindowHwnd, before);
            }
            return okRes;
        }

        private Dictionary<string, object> ExecuteWaitEl(Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            string refId = GetStepOrReqRefId(p);
            IntPtr targetWindowHwnd = ResolveWindowHwnd(p);
            if (targetWindowHwnd == IntPtr.Zero && refId.Length > 0)
            {
                targetWindowHwnd = ResolveHwndFromRefId(refId);
            }

            FocusTelemetryState before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);

            string state = GetStringParam(p, "state", "present").Trim().ToLowerInvariant();
            if (state.Length == 0 || state == "visible" || state == "exists" || state == "found" || state == "open")
            {
                state = "present";
            }
            else if (state == "closed" || state == "disappeared" || state == "hidden" || state == "removed")
            {
                state = "gone";
            }
            else if (state == "ready" || state == "clickable")
            {
                state = "enabled";
            }
            if (state != "present" && state != "enabled" && state != "gone")
            {
                return BuildStructuredActionError(
                    "wait_el",
                    "INVALID_WAIT_EL_PARAMS",
                    "Unsupported wait_el state '" + state + "'. Expected 'present', 'enabled', or 'gone'.",
                    "Usa state: 'present' | 'enabled' | 'gone' con almeno un selettore (target_role, target_name_contains, automation_id).",
                    targetWindowHwnd,
                    before,
                    inBatch,
                    sw);
            }

            int timeoutMs = Math.Max(200, Math.Min(30000, GetIntParam(p, "timeout_ms", 5000)));
            int pollMs = Math.Max(40, Math.Min(500, GetIntParam(p, "poll_ms", 80)));

            bool hasSelectors =
                GetStringParam(p, "target_role", "").Trim().Length > 0 ||
                GetStringParam(p, "target_name_contains", "").Trim().Length > 0 ||
                GetStringParam(p, "name_contains", "").Trim().Length > 0 ||
                GetStringParam(p, "automation_id", "").Trim().Length > 0 ||
                GetStringParam(p, "name", "").Trim().Length > 0 ||
                GetStringParam(p, "control_type", "").Trim().Length > 0 ||
                GetStringParam(p, "contains", "").Trim().Length > 0;

            if (!hasSelectors)
            {
                return BuildStructuredActionError(
                    "wait_el",
                    "INVALID_WAIT_EL_PARAMS",
                    "wait_el requires at least one element selector.",
                    "Specifica almeno un selettore per wait_el (target_role, target_name_contains, name_contains o automation_id).",
                    targetWindowHwnd,
                    before,
                    inBatch,
                    sw);
            }

            string reqWaitSel = GetStringParam(p, "target_name_contains", GetStringParam(p, "name_contains", GetStringParam(p, "name", GetStringParam(p, "contains", "")))).Trim();
            string reqWaitRole = GetStringParam(p, "target_role", GetStringParam(p, "control_type", "")).Trim();
            string reqWaitAutoId = GetStringParam(p, "automation_id", "").Trim();

            if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd))
            {
                Dictionary<string, object> invWaitErr = BuildStructuredActionError(
                    "wait_el",
                    "INVALID_HWND",
                    "Target window is invalid or closed for wait_el.",
                    "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                    targetWindowHwnd,
                    before,
                    inBatch,
                    sw);
                invWaitErr["reality_snapshot"] = BuildCompactRealitySnapshot(targetWindowHwnd, reqWaitSel, reqWaitRole, reqWaitAutoId, false, true);
                return invWaitErr;
            }

            int sinceBeat = 0;
            while (true)
            {
                if (IsPanicStopRequested())
                {
                    sw.Stop();
                    return BuildAbortedResponse("wait_el", targetWindowHwnd, before, sw.ElapsedMilliseconds);
                }

                if (!NativeMethods.IsWindow(targetWindowHwnd))
                {
                    Dictionary<string, object> closedWaitErr = BuildStructuredActionError(
                        "wait_el",
                        "INVALID_HWND",
                        "Target window closed while waiting for element.",
                        "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                        targetWindowHwnd,
                        before,
                        inBatch,
                        sw);
                    closedWaitErr["reality_snapshot"] = BuildCompactRealitySnapshot(targetWindowHwnd, reqWaitSel, reqWaitRole, reqWaitAutoId, false, true);
                    return closedWaitErr;
                }

                IntPtr foundEl = IntPtr.Zero;
                string matchedName = "";
                string matchedRole = "";
                bool matched = false;
                try
                {
                    if (state == "gone")
                    {
                        bool anyVisible = FindMatchingElementWithOr(targetWindowHwnd, p, true, false, out foundEl, out matchedName, out matchedRole);
                        matched = !anyVisible;
                        if (matched)
                        {
                            matchedName = "";
                            matchedRole = "";
                        }
                    }
                    else if (state == "enabled")
                    {
                        matched = FindMatchingElementWithOr(targetWindowHwnd, p, true, true, out foundEl, out matchedName, out matchedRole);
                    }
                    else
                    {
                        matched = FindMatchingElementWithOr(targetWindowHwnd, p, true, false, out foundEl, out matchedName, out matchedRole);
                    }
                }
                finally
                {
                    if (foundEl != IntPtr.Zero)
                    {
                        UiaCom.SafeRelease(ref foundEl);
                    }
                }

                if (matched)
                {
                    sw.Stop();
                    Dictionary<string, object> okRes = new Dictionary<string, object>();
                    okRes["ok"] = true;
                    okRes["action"] = "wait_el";
                    okRes["elapsed_ms"] = sw.ElapsedMilliseconds;
                    okRes["state"] = state;
                    okRes["matched_name"] = matchedName;
                    okRes["matched_role"] = matchedRole;
                    okRes["hwnd"] = FormatHwnd(targetWindowHwnd);
                    if (inBatch)
                    {
                        okRes["method_used"] = "UIA_WaitEl";
                        okRes["duration_ms"] = sw.ElapsedMilliseconds;
                        okRes["focus_stolen"] = false;
                    }
                    else
                    {
                        AttachAntiHallucinationTelemetry(okRes, "UIA_WaitEl", sw.ElapsedMilliseconds, targetWindowHwnd, before);
                    }
                    return okRes;
                }

                long elapsedNow = sw.ElapsedMilliseconds;
                if (elapsedNow >= timeoutMs)
                {
                    break;
                }

                int remaining = (int)(timeoutMs - elapsedNow);
                int sleepChunk = Math.Min(pollMs, Math.Max(10, remaining));
                Thread.Sleep(sleepChunk);
                sinceBeat += sleepChunk;
                if (_physicalScopeDepth > 0 && sinceBeat >= 1000)
                {
                    HeartbeatPhysicalScope(4500);
                    sinceBeat = 0;
                }
            }

            sw.Stop();
            Dictionary<string, object> timeoutRes = new Dictionary<string, object>();
            timeoutRes["ok"] = false;
            timeoutRes["action"] = "wait_el";
            timeoutRes["error_code"] = "WAIT_EL_TIMEOUT";
            timeoutRes["elapsed_ms"] = sw.ElapsedMilliseconds;
            timeoutRes["state"] = state;
            timeoutRes["hwnd"] = FormatHwnd(targetWindowHwnd);
            timeoutRes["error"] = "wait_el timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms waiting for state '" + state + "'.";
            timeoutRes["recovery_hint"] = "Elemento non in stato '" + state + "' entro " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms: verifica con cu_inspect(mode:'snapshot', diff:false) o aumenta timeout_ms.";
            timeoutRes["reality_snapshot"] = BuildCompactRealitySnapshot(targetWindowHwnd, reqWaitSel, reqWaitRole, reqWaitAutoId, true, false);
            if (inBatch)
            {
                timeoutRes["method_used"] = "UIA_WaitEl_Timeout";
                timeoutRes["duration_ms"] = sw.ElapsedMilliseconds;
                timeoutRes["focus_stolen"] = false;
            }
            else
            {
                AttachAntiHallucinationTelemetry(timeoutRes, "UIA_WaitEl_Timeout", sw.ElapsedMilliseconds, targetWindowHwnd, before);
            }
            return timeoutRes;
        }

        private Dictionary<string, object> ExecuteCloseWindow(Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            IntPtr targetWindowHwnd = ResolveWindowHwnd(p);
            if (targetWindowHwnd == IntPtr.Zero)
            {
                string refId = GetStepOrReqRefId(p);
                if (refId.Length > 0)
                {
                    targetWindowHwnd = ResolveHwndFromRefId(refId);
                }
            }
            FocusTelemetryState before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);

            if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd))
            {
                sw.Stop();
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["action"] = "close_window";
                errRes["error_code"] = "WINDOW_NOT_FOUND";
                errRes["error"] = "close_window: target window not found or invalid hwnd.";
                errRes["recovery_hint"] = "Specifica hwnd, process o title_contains validi (es. da cu_observe).";
                if (inBatch)
                {
                    errRes["method_used"] = "Win32_PostMessage_WM_CLOSE";
                    errRes["duration_ms"] = sw.ElapsedMilliseconds;
                    errRes["focus_stolen"] = false;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(errRes, "Win32_PostMessage_WM_CLOSE", sw.ElapsedMilliseconds, IntPtr.Zero, before);
                    errRes["focus_stolen"] = false;
                }
                return errRes;
            }

            uint closeTargetPid = 0;
            List<Dictionary<string, object>> beforePidWindows = null;
            if (!inBatch)
            {
                NativeMethods.GetWindowThreadProcessId(targetWindowHwnd, out closeTargetPid);
                if (closeTargetPid > 0)
                {
                    beforePidWindows = GetVisibleTopLevelWindowsByPid((int)closeTargetPid);
                }
            }

            bool posted = NativeMethods.PostMessage(targetWindowHwnd, NativeMethods.WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
            sw.Stop();

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = posted;
            res["action"] = "close_window";
            res["hwnd"] = FormatHwnd(targetWindowHwnd);
            res["posted"] = posted;
            if (!posted)
            {
                res["error_code"] = "CLOSE_WINDOW_FAILED";
                res["error"] = "PostMessage(WM_CLOSE) failed for hwnd " + FormatHwnd(targetWindowHwnd) + ".";
                res["recovery_hint"] = "Verifica che la finestra esista ancora con cu_observe.";
            }
            else if (!inBatch)
            {
                EnrichPostCloseSituation(res, targetWindowHwnd, beforePidWindows, p);
            }
            else
            {
                for (int bp = 0; bp < 6; bp++)
                {
                    if (!NativeMethods.IsWindow(targetWindowHwnd) || !NativeMethods.IsWindowVisible(targetWindowHwnd))
                    {
                        break;
                    }
                    Thread.Sleep(20);
                }
                if (NativeMethods.IsWindow(targetWindowHwnd) && NativeMethods.IsWindowVisible(targetWindowHwnd))
                {
                    EnrichCloseVerificationGuards(res, targetWindowHwnd, null);
                }
                else
                {
                    res["window_closed"] = true;
                }
            }
            string methodUsed = "Win32_PostMessage_WM_CLOSE";
            if (inBatch)
            {
                res["method_used"] = methodUsed;
                res["duration_ms"] = sw.ElapsedMilliseconds;
                res["focus_stolen"] = false;
            }
            else
            {
                AttachAntiHallucinationTelemetry(res, methodUsed, sw.ElapsedMilliseconds, targetWindowHwnd, before);
                res["focus_stolen"] = false;
            }
            return res;
        }

        private Dictionary<string, object> HandleAction(Dictionary<string, object> p, bool inBatch = false)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();
            NormalizeActionParams(p);
            if (!inBatch && GetBoolParam(p, "screenshot_after", false))
            {
                ClearLatestShot();
            }

            string rawActionCheck = GetStringParam(p, "action", GetStringParam(p, "op", GetStringParam(p, "type", ""))).Trim().ToLowerInvariant();
            if (rawActionCheck == "expect")
            {
                return ExecuteExpect(p, inBatch);
            }
            if (rawActionCheck == "wait_el")
            {
                return ExecuteWaitEl(p, inBatch);
            }
            if (rawActionCheck == "launch_app" || rawActionCheck == "launch" || rawActionCheck == "start_app")
            {
                bool launchNeedsOverlay = !inBatch && (GetBoolParam(p, "show_overlay", false) || GetBoolParam(p, "simulate_panic_stop", false));
                if (launchNeedsOverlay) BeginActiveOperation(p);
                try
                {
                    if (IsPanicStopRequested())
                    {
                        sw.Stop();
                        return BuildAbortedResponse("launch_app", IntPtr.Zero, null, sw.ElapsedMilliseconds);
                    }
                    Dictionary<string, object> launchRes = ExecuteLaunchApp(p, inBatch);
                    AttachSnapshotAfterIfRequested(launchRes, p, inBatch, IntPtr.Zero);
                    AttachScreenshotAfterIfRequested(launchRes, p, inBatch, IntPtr.Zero);
                    return launchRes;
                }
                finally
                {
                    if (launchNeedsOverlay) EndActiveOperation();
                }
            }
            if (rawActionCheck == "close_window" || rawActionCheck == "close_app" || rawActionCheck == "close" || rawActionCheck == "quit" || rawActionCheck == "exit")
            {
                if (!inBatch) BeginActiveOperation(p);
                try
                {
                    if (IsPanicStopRequested())
                    {
                        sw.Stop();
                        return BuildAbortedResponse("close_window", ResolveWindowHwnd(p), null, sw.ElapsedMilliseconds);
                    }
                    Dictionary<string, object> closeRes = ExecuteCloseWindow(p, inBatch);
                    AttachScreenshotAfterIfRequested(closeRes, p, inBatch, IntPtr.Zero);
                    return closeRes;
                }
                finally
                {
                    if (!inBatch) EndActiveOperation();
                }
            }
            if (rawActionCheck == "move_window" || rawActionCheck == "move" || rawActionCheck == "move_to_monitor" ||
                rawActionCheck == "move_resize" || rawActionCheck == "set_bounds" || rawActionCheck == "reposition" ||
                rawActionCheck == "resize_window" || rawActionCheck == "resize" ||
                rawActionCheck == "window_state" || rawActionCheck == "maximize" || rawActionCheck == "minimize" || rawActionCheck == "restore")
            {
                if (!inBatch) BeginActiveOperation(p);
                try
                {
                    if (IsPanicStopRequested())
                    {
                        sw.Stop();
                        return BuildAbortedResponse(rawActionCheck, ResolveWindowHwnd(p), null, sw.ElapsedMilliseconds);
                    }
                    Dictionary<string, object> winRes = ExecuteWindowManagement(rawActionCheck, p, inBatch);
                    AttachSnapshotAfterIfRequested(winRes, p, inBatch, ResolveWindowHwnd(p));
                    AttachScreenshotAfterIfRequested(winRes, p, inBatch, ResolveWindowHwnd(p));
                    return winRes;
                }
                finally
                {
                    if (!inBatch) EndActiveOperation();
                }
            }
            if (rawActionCheck == "watch" || rawActionCheck == "wait_change" || rawActionCheck == "wait_for")
            {
                Dictionary<string, object> watchRes = HandleWatch(p);
                AttachScreenshotAfterIfRequested(watchRes, p, inBatch, ResolveWindowHwnd(p));
                return watchRes;
            }
            if (rawActionCheck == "physical_click" || rawActionCheck == "cu_physical_click" || rawActionCheck == "bg_physical_click")
            {
                Dictionary<string, object> physRes = ExecutePhysicalClickFromAction(p, inBatch);
                if (!inBatch)
                {
                    EnsureAutoPopupSnapshotAndHint(physRes, p);
                    AttachSnapshotAfterIfRequested(physRes, p, inBatch, ResolveWindowHwnd(p));
                    PromoteBlockingDialogFromChildSnapshots(physRes);
                    AttachScreenshotAfterIfRequested(physRes, p, inBatch, ResolveWindowHwnd(p));
                }
                return physRes;
            }
            if (rawActionCheck == "physical_type" || rawActionCheck == "cu_physical_type" || rawActionCheck == "bg_physical_type")
            {
                Dictionary<string, object> physTypeRes = ExecutePhysicalTypeFromAction(p, inBatch);
                if (!inBatch)
                {
                    AttachSnapshotAfterIfRequested(physTypeRes, p, inBatch, ResolveWindowHwnd(p));
                    PromoteBlockingDialogFromChildSnapshots(physTypeRes);
                    AttachScreenshotAfterIfRequested(physTypeRes, p, inBatch, ResolveWindowHwnd(p));
                }
                return physTypeRes;
            }
            if (rawActionCheck == "key_down" || rawActionCheck == "key_up" ||
                rawActionCheck == "mouse_move" || rawActionCheck == "mouse_down" || rawActionCheck == "mouse_up")
            {
                Dictionary<string, object> primRes = ExecutePhysicalInputPrimitive(rawActionCheck, p, inBatch);
                AttachSnapshotAfterIfRequested(primRes, p, inBatch, ResolveWindowHwnd(p));
                AttachScreenshotAfterIfRequested(primRes, p, inBatch, ResolveWindowHwnd(p));
                return primRes;
            }

            string topRefId = GetStepOrReqRefId(p);
            if (rawActionCheck.Length == 0 && topRefId.Length == 0)
            {
                ArrayList batchSteps = GetBatchRawSteps(p);
                if (batchSteps != null && batchSteps.Count > 0)
                {
                    return HandleBatch(p);
                }
            }

            string rawAction = GetStringParam(p, "action", GetStringParam(p, "op", GetStringParam(p, "type", ""))).Trim().ToLowerInvariant();
            string refId = topRefId;
            string wantAutoId = GetStringParam(p, "automation_id", "").Trim();
            string wantName = GetStringParam(p, "name", "").Trim();
            string wantType = GetStringParam(p, "control_type", "").Trim();
            string wantContains = GetStringParam(p, "contains", "").Trim();
            string wantTargetRole = GetStringParam(p, "target_role", "").Trim();
            string wantTargetNameContains = GetStringParam(p, "target_name_contains", "").Trim();
            bool hasSelectors = refId.Length > 0 || wantAutoId.Length > 0 || wantName.Length > 0 || wantType.Length > 0 || wantContains.Length > 0 || wantTargetRole.Length > 0 || wantTargetNameContains.Length > 0;
            bool hasWindowCoords = p != null && p.ContainsKey("x") && p.ContainsKey("y") && p["x"] != null && p["y"] != null;
            bool hasScreenCoords = p != null && p.ContainsKey("screen_x") && p.ContainsKey("screen_y") && p["screen_x"] != null && p["screen_y"] != null;
            bool hasAnyCoords = hasWindowCoords || hasScreenCoords || HasSpatialAnchorOrCoordParam(p);

            if (rawAction.Length == 0 && !hasSelectors && !hasAnyCoords)
            {
                return BuildInvalidActionResponse(rawAction, inBatch, sw);
            }

            string action = NormalizeActionName(rawAction.Length > 0 ? rawAction : "invoke", hasSelectors, hasAnyCoords);
            if (!IsValidActionName(action, false))
            {
                return BuildInvalidActionResponse(rawAction, inBatch, sw);
            }

            string reqButton = NormalizeMouseButtonName(GetStringParam(p, "button", "left"));
            if (reqButton != "left")
            {
                if (action == "click_at" || action == "win32_click_at")
                {
                    if (reqButton == "right") action = "right_click_at";
                    else if (reqButton == "middle") action = "middle_click_at";
                    else if (reqButton == "double") action = "double_click_at";
                }
                else if (action == "invoke" || action == "win32_click")
                {
                    if (reqButton == "right") action = "right_click";
                    else if (reqButton == "middle") action = "middle_click";
                    else if (reqButton == "double") action = "double_click";
                }
            }

            bool isReadOnlyAction = (action == "read" || action == "read_value");
            if (!inBatch && !isReadOnlyAction)
            {
                BeginActiveOperation(p);
            }

            try
            {
                if (IsPanicStopRequested())
                {
                    sw.Stop();
                    return BuildAbortedResponse(action, ResolveWindowHwnd(p), null, sw.ElapsedMilliseconds);
                }

                bool isCoordinateClick =
                    action == "click_at" ||
                    action == "win32_click_at" ||
                    action == "double_click_at" ||
                    action == "right_click_at" ||
                    action == "middle_click_at";
                bool isDragAndDrop = (action == "drag_and_drop");
                bool isMouseWheel = (action == "mouse_wheel");
                bool isCoordBasedAction = isCoordinateClick || isDragAndDrop || isMouseWheel;

                bool isSendKeysPost = (action == "send_keys_post" || action == "type_text");

                string valueStr = GetStringParam(p, "value", GetStringParam(p, "text", ""));
                bool useMsaaFallback = GetBoolParam(p, "use_msaa_fallback", true);
                bool useWin32Fallback = GetBoolParam(p, "use_win32_post_fallback", true);
                bool hasExplicitAllowFg = p != null && (p.ContainsKey("allow_foreground_fallback") || p.ContainsKey("allow_physical_fallback"));
                bool forceForegroundFallback = GetBoolParam(p, "force_foreground_fallback", false);
                bool allowPhysicalFallback = forceForegroundFallback ||
                    GetBoolParam(p, "allow_foreground_fallback", GetBoolParam(p, "allow_physical_fallback", false));
                bool hasStepModifiers = HasModifiersParam(p);
                int holdMs = Math.Max(0, Math.Min(5000, GetIntParam(p, "hold_ms", 0)));

                IntPtr explicitWindowHwnd = ResolveWindowHwnd(p);
                IntPtr targetWindowHwnd = IntPtr.Zero;
                IntPtr el = IntPtr.Zero;
                bool releaseEl = false;
                bool autoUnminimized = false;
                FocusTelemetryState before = null;
                CachedElementEntry cachedEntry = null;
                string autoResolvedRefNote = null;
                string autoRetargetedDialogHwnd = null;

                bool confirmCritical = GetBoolParam(p, "confirm_critical_action", GetBoolParam(p, "allow_critical", false));
                if (!confirmCritical && (action == "invoke" || action == "msaa_default_action" || action == "win32_click" || action == "double_click"))
                {
                    string preCheckLabel = !string.IsNullOrEmpty(wantName) ? wantName : refId.Replace('_', ' ');
                    if (IsCriticalDestructiveTarget(preCheckLabel))
                    {
                        FocusTelemetryState preBefore = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(explicitWindowHwnd);
                        sw.Stop();
                        Dictionary<string, object> safeRes = new Dictionary<string, object>();
                        safeRes["ok"] = false;
                        safeRes["action"] = action;
                        safeRes["error_code"] = "SAFE_DRAFT_BLOCKED";
                        safeRes["safe_draft_blocked"] = true;
                        safeRes["requires_confirmation"] = "confirm_critical_action";
                        safeRes["blocked_target"] = !string.IsNullOrEmpty(wantName) ? wantName : refId;
                        safeRes["error"] = "Safe Drafts by Default: critical/irreversible action '" + safeRes["blocked_target"] + "' blocked. Ask explicit user confirmation and retry with confirm_critical_action: true.";
                        safeRes["recovery_hint"] = "Azione critica bloccata dal guardrail: chiedi conferma esplicita all'utente e riprova con confirm_critical_action:true.";
                        if (explicitWindowHwnd != IntPtr.Zero) safeRes["hwnd"] = FormatHwnd(explicitWindowHwnd);
                        AttachAntiHallucinationTelemetry(safeRes, "SafeDrafts_GuardrailBlocked", sw.ElapsedMilliseconds, explicitWindowHwnd, preBefore);
                        return safeRes;
                    }
                }

                bool hasExplicitHwndParam = p != null && p.ContainsKey("hwnd") && p["hwnd"] != null && p["hwnd"].ToString().Trim().Length > 0;
                bool hasSemanticSelectors = wantAutoId.Length > 0 || wantName.Length > 0 || wantType.Length > 0 || wantContains.Length > 0 || wantTargetRole.Length > 0 || wantTargetNameContains.Length > 0;

                if (isCoordBasedAction)
                {
                    if (refId.Length > 0 && TryResolveRefEntry(refId, explicitWindowHwnd, out cachedEntry) && cachedEntry.WindowHwnd != IntPtr.Zero)
                    {
                        targetWindowHwnd = cachedEntry.WindowHwnd;
                    }
                    else
                    {
                        targetWindowHwnd = explicitWindowHwnd;
                        if (targetWindowHwnd == IntPtr.Zero && refId.Length > 0)
                        {
                            targetWindowHwnd = ResolveHwndFromRefId(refId);
                        }
                    }
                    if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd))
                    {
                        FocusTelemetryState errBefore = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);
                        if (refId.Length > 0 && !hasExplicitHwndParam && targetWindowHwnd == IntPtr.Zero)
                        {
                            return BuildStructuredActionError(
                                action,
                                "STALE_REF",
                                "Ref '" + refId + "' not found or expired for " + action + ".",
                                BuildStaleRefRecoveryHint(refId, IntPtr.Zero),
                                IntPtr.Zero,
                                errBefore,
                                inBatch,
                                sw);
                        }
                        return BuildStructuredActionError(
                            action,
                            "INVALID_HWND",
                            "Cannot resolve valid target window for " + action + ".",
                            "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                            targetWindowHwnd,
                            errBefore,
                            inBatch,
                            sw);
                    }
                    before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);
                    bool preIconic = NativeMethods.IsIconic(targetWindowHwnd);
                    autoUnminimized = EnsureWindowRestoredIfMinimized(targetWindowHwnd, action, p);
                    if ((autoUnminimized || preIconic) && p != null) p["_target_was_iconic"] = true;
                }
                else if (refId.Length > 0 && TryResolveRefEntry(refId, explicitWindowHwnd, out cachedEntry) && cachedEntry.ElementPtr != IntPtr.Zero)
                {
                    el = cachedEntry.ElementPtr;
                    targetWindowHwnd = cachedEntry.WindowHwnd;
                    if (targetWindowHwnd != IntPtr.Zero && !NativeMethods.IsWindow(targetWindowHwnd))
                    {
                        FocusTelemetryState errBefore = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);
                        return BuildStructuredActionError(
                            action,
                            "INVALID_HWND",
                            "Target window for ref '" + refId + "' is no longer valid or closed.",
                            "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                            targetWindowHwnd,
                            errBefore,
                            inBatch,
                            sw);
                    }
                    before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);
                    bool preIconic = targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd) && NativeMethods.IsIconic(targetWindowHwnd);
                    autoUnminimized = EnsureWindowRestoredIfMinimized(targetWindowHwnd, action, p);
                    if ((autoUnminimized || preIconic) && p != null) p["_target_was_iconic"] = true;
                }
                else
                {
                    targetWindowHwnd = explicitWindowHwnd;
                    if (targetWindowHwnd == IntPtr.Zero && refId.Length > 0)
                    {
                        targetWindowHwnd = ResolveHwndFromRefId(refId);
                    }
                    if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd))
                    {
                        FocusTelemetryState errBefore = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);
                        if (refId.Length > 0 && !hasExplicitHwndParam && targetWindowHwnd == IntPtr.Zero)
                        {
                            return BuildStructuredActionError(
                                action,
                                "STALE_REF",
                                "Ref '" + refId + "' not found or expired.",
                                BuildStaleRefRecoveryHint(refId, IntPtr.Zero),
                                IntPtr.Zero,
                                errBefore,
                                inBatch,
                                sw);
                        }
                        return BuildStructuredActionError(
                            action,
                            "INVALID_HWND",
                            "Target window is invalid, closed, or cannot be resolved for " + action + ".",
                            "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                            targetWindowHwnd,
                            errBefore,
                            inBatch,
                            sw);
                    }
                    before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(targetWindowHwnd);
                    bool preIconic = NativeMethods.IsIconic(targetWindowHwnd);
                    autoUnminimized = EnsureWindowRestoredIfMinimized(targetWindowHwnd, action, p);
                    if ((autoUnminimized || preIconic) && p != null) p["_target_was_iconic"] = true;

                    if (refId.Length > 0 && !hasSemanticSelectors)
                    {
                        CachedElementEntry autoEntry;
                        string autoNote;
                        if (TryFacilitatorAutoResolveRef(refId, targetWindowHwnd, action, out autoEntry, out autoNote) &&
                            autoEntry != null &&
                            autoEntry.ElementPtr != IntPtr.Zero)
                        {
                            cachedEntry = autoEntry;
                            el = autoEntry.ElementPtr;
                            if (autoEntry.WindowHwnd != IntPtr.Zero)
                            {
                                targetWindowHwnd = autoEntry.WindowHwnd;
                            }
                            autoResolvedRefNote = autoEntry.RefId;
                        }
                        else
                        {
                            Dictionary<string, object> staleErr = BuildStructuredActionError(
                                action,
                                "STALE_REF",
                                "Ref '" + refId + "' not found or expired in window " + FormatHwnd(targetWindowHwnd) + ".",
                                BuildStaleRefRecoveryHint(refId, targetWindowHwnd),
                                targetWindowHwnd,
                                before,
                                inBatch,
                                sw);
                            List<string> dymStale = BuildDidYouMeanCandidates(refId, targetWindowHwnd, 3);
                            if (dymStale.Count > 0) staleErr["did_you_mean"] = dymStale;
                            return staleErr;
                        }
                    }

                    if (el == IntPtr.Zero && (!isSendKeysPost || hasSemanticSelectors))
                    {
                        el = FindSingleElementBySelectors(targetWindowHwnd, p);
                        if (el == IntPtr.Zero && !isSendKeysPost)
                        {
                            if (refId.Length > 0)
                            {
                                CachedElementEntry autoEntry2;
                                string autoNote2;
                                if (TryFacilitatorAutoResolveRef(refId, targetWindowHwnd, action, out autoEntry2, out autoNote2) &&
                                    autoEntry2 != null &&
                                    autoEntry2.ElementPtr != IntPtr.Zero)
                                {
                                    cachedEntry = autoEntry2;
                                    el = autoEntry2.ElementPtr;
                                    if (autoEntry2.WindowHwnd != IntPtr.Zero)
                                    {
                                        targetWindowHwnd = autoEntry2.WindowHwnd;
                                    }
                                    autoResolvedRefNote = autoEntry2.RefId;
                                }
                            }
                            if (el == IntPtr.Zero)
                            {
                                if (refId.Length > 0)
                                {
                                    Dictionary<string, object> staleErr2 = BuildStructuredActionError(
                                        action,
                                        "STALE_REF",
                                        "Ref '" + refId + "' not found or expired in window " + FormatHwnd(targetWindowHwnd) + ".",
                                        BuildStaleRefRecoveryHint(refId, targetWindowHwnd),
                                        targetWindowHwnd,
                                        before,
                                        inBatch,
                                        sw);
                                    List<string> dymStale2 = BuildDidYouMeanCandidates(refId, targetWindowHwnd, 3);
                                    if (dymStale2.Count > 0) staleErr2["did_you_mean"] = dymStale2;
                                    return staleErr2;
                                }

                                // Pilastro 4: Check if a blocking modal dialog is active; auto-retarget if selector matches unambiguously
                                IntPtr retargetedDlgHwnd;
                                IntPtr retargetedDlgEl;
                                Dictionary<string, object> blockingDlgOnNotFound;
                                if (TryAutoRetargetActionToBlockingDialog(targetWindowHwnd, action, p, out retargetedDlgHwnd, out retargetedDlgEl, out blockingDlgOnNotFound) &&
                                    retargetedDlgEl != IntPtr.Zero)
                                {
                                    el = retargetedDlgEl;
                                    releaseEl = true;
                                    if (retargetedDlgHwnd != IntPtr.Zero)
                                    {
                                        targetWindowHwnd = retargetedDlgHwnd;
                                        autoRetargetedDialogHwnd = FormatHwnd(retargetedDlgHwnd);
                                    }
                                }
                                else
                                {
                                    Dictionary<string, object> notFoundErr = BuildStructuredActionError(
                                        action,
                                        "ELEMENT_NOT_FOUND",
                                        "Target element not found for selector in window " + FormatHwnd(targetWindowHwnd) + ".",
                                        "Elemento non trovato con i selettori specificati: esegui cu_inspect(mode:'snapshot', diff:false) per verificare i controlli disponibili.",
                                        targetWindowHwnd,
                                        before,
                                        inBatch,
                                        sw);
                                    if (blockingDlgOnNotFound != null)
                                    {
                                        notFoundErr["blocking_dialog"] = blockingDlgOnNotFound;
                                    }
                                    string dymQuery = !string.IsNullOrEmpty(wantName)
                                        ? wantName
                                        : (!string.IsNullOrEmpty(wantAutoId)
                                            ? wantAutoId
                                            : (!string.IsNullOrEmpty(wantTargetNameContains) ? wantTargetNameContains : wantContains));
                                    List<string> dymFound = BuildDidYouMeanCandidates(dymQuery, targetWindowHwnd, 3);
                                    if (dymFound.Count > 0) notFoundErr["did_you_mean"] = dymFound;
                                    return notFoundErr;
                                }
                            }
                        }
                        if (el != IntPtr.Zero && cachedEntry == null)
                        {
                            releaseEl = true;
                        }
                    }
                }

                string matchedName = "";
                string matchedRole = "";
                if (cachedEntry != null)
                {
                    matchedName = cachedEntry.Name ?? "";
                    matchedRole = cachedEntry.Role ?? "";
                }
                else if (el != IntPtr.Zero)
                {
                    matchedName = UiaCom.GetElementName(el) ?? "";
                    matchedRole = UiaCom.ControlTypeIdToRole(UiaCom.GetElementControlType(el)) ?? "";
                }

                // Safe Drafts by Default Guardrail Check
                if (!confirmCritical && (action == "invoke" || action == "msaa_default_action" || action == "win32_click" || action == "double_click"))
                {
                    string candidateLabel = "";
                    if (cachedEntry != null && !string.IsNullOrEmpty(cachedEntry.Name))
                    {
                        candidateLabel = cachedEntry.Name;
                    }
                    else if (el != IntPtr.Zero)
                    {
                        candidateLabel = UiaCom.GetElementName(el);
                    }
                    if (string.IsNullOrEmpty(candidateLabel))
                    {
                        candidateLabel = wantName;
                    }
                    if (IsCriticalDestructiveTarget(candidateLabel) || IsCriticalDestructiveTarget(wantName))
                    {
                        string blockedName = !string.IsNullOrEmpty(candidateLabel) ? candidateLabel : wantName;
                        if (releaseEl && el != IntPtr.Zero) UiaCom.SafeRelease(ref el);
                        sw.Stop();
                        Dictionary<string, object> safeRes = new Dictionary<string, object>();
                        safeRes["ok"] = false;
                        safeRes["action"] = action;
                        safeRes["error_code"] = "SAFE_DRAFT_BLOCKED";
                        safeRes["safe_draft_blocked"] = true;
                        safeRes["requires_confirmation"] = "confirm_critical_action";
                        safeRes["blocked_target"] = blockedName;
                        safeRes["error"] = "Safe Drafts by Default: critical/irreversible action '" + blockedName + "' blocked. Ask explicit user confirmation and retry with confirm_critical_action: true.";
                        safeRes["recovery_hint"] = "Azione critica bloccata dal guardrail: chiedi conferma esplicita all'utente e riprova con confirm_critical_action:true.";
                        if (targetWindowHwnd != IntPtr.Zero) safeRes["hwnd"] = FormatHwnd(targetWindowHwnd);
                        AttachAntiHallucinationTelemetry(safeRes, "SafeDrafts_GuardrailBlocked", sw.ElapsedMilliseconds, targetWindowHwnd, before);
                        return safeRes;
                    }
                }

                if (inBatch && HasAnyHeldPhysicalInput() &&
                    (isCoordinateClick || action == "double_click" || action == "right_click" || action == "middle_click" || action == "invoke" || isMouseWheel))
                {
                    forceForegroundFallback = true;
                    allowPhysicalFallback = true;
                }

                if (IsShellTrayOrOverflowWindow(targetWindowHwnd) && !hasExplicitAllowFg &&
                    (action == "right_click" || action == "right_click_at" ||
                     action == "middle_click" || action == "middle_click_at" ||
                     action == "double_click" || action == "double_click_at"))
                {
                    allowPhysicalFallback = true;
                }

                bool hasExplicitKeepPopup = p != null && p.ContainsKey("keep_popup_open") && p["keep_popup_open"] != null &&
                    !GetBoolParam(p, "_keep_popup_inherited", false);
                bool keepPopupOpenParam = GetBoolParam(p, "keep_popup_open", true);
                bool explicitKeepPopupTrue = hasExplicitKeepPopup && keepPopupOpenParam;
                bool explicitKeepPopupFalse = hasExplicitKeepPopup && !keepPopupOpenParam;

                bool useCrossPidPopup = IsShellWindow(targetWindowHwnd) ||
                    IsTransientMenuOrPopupWindow(targetWindowHwnd) ||
                    action == "right_click" ||
                    action == "right_click_at";

                bool trackPopupSpawn =
                    isCoordinateClick ||
                    action == "invoke" ||
                    action == "msaa_default_action" ||
                    action == "win32_click" ||
                    action == "double_click" ||
                    action == "right_click" ||
                    action == "middle_click" ||
                    action == "expand" ||
                    ((isSendKeysPost || action == "set_value") && GetBoolParam(p, "press_enter", false));

                if (inBatch)
                {
                    if (explicitKeepPopupFalse)
                    {
                        trackPopupSpawn = false;
                    }
                    else if (!explicitKeepPopupTrue && !useCrossPidPopup && action != "expand" && action != "middle_click")
                    {
                        // Inside cu_batch, invoke/click_at/double_click/set_value steps without explicit
                        // keep_popup_open: true skip the 720ms popup-polling sleep loop.
                        trackPopupSpawn = false;
                    }
                }
                uint targetPid = 0;
                int secondaryPid = 0;
                List<Dictionary<string, object>> beforeWindows = null;
                List<Dictionary<string, object>> beforeSecondaryWindows = null;
                HashSet<long> beforeAllVisibleHwnds = null;
                if (targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
                {
                    NativeMethods.GetWindowThreadProcessId(targetWindowHwnd, out targetPid);
                    if (targetPid > 0 && p != null)
                    {
                        p["_fallback_pid"] = (int)targetPid;
                    }
                    if (trackPopupSpawn)
                    {
                        beforeAllVisibleHwnds = new HashSet<long>();
                        EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                        {
                            if (NativeMethods.IsWindowVisible(hWnd))
                            {
                                beforeAllVisibleHwnds.Add(hWnd.ToInt64());
                            }
                            return true;
                        });
                        if (useCrossPidPopup)
                        {
                            beforeWindows = GetVisibleTopLevelWindowsAll(true);
                        }
                        else if (targetPid > 0)
                        {
                            beforeWindows = GetVisibleTopLevelWindowsByPid((int)targetPid);
                        }
                        if (!useCrossPidPopup && el != IntPtr.Zero)
                        {
                            int elPid = UiaCom.GetElementProcessId(el);
                            if (elPid > 0 && elPid != (int)targetPid)
                            {
                                secondaryPid = elPid;
                                beforeSecondaryWindows = GetVisibleTopLevelWindowsByPid(secondaryPid);
                            }
                        }
                    }
                }

                string methodUsed = "None";
                string telemetryReason = GetStringParam(p, "reason", "");
                bool ok = false;
                bool usedPhysicalClickFallback = false;
                List<Dictionary<string, object>> preDetectedSpawned = null;
                string errorDetail = null;
                Dictionary<string, object> extraData = new Dictionary<string, object>();
                ActionPreState actionPreState = CaptureRichActionPreState(targetWindowHwnd, el, action, p);
                ActionPostElementState actionPostElState = null;
                bool setValueNoVisibleChange = false;

                try
                {
                    if (isCoordinateClick)
                    {
                        int resScreenX, resScreenY, resWinX, resWinY;
                        bool resIsScreen, resAutoScreen;
                        bool resolvedPt = TryResolveSpatialPoint(
                            p,
                            targetWindowHwnd,
                            new string[] { "x" },
                            new string[] { "y" },
                            new string[] { "anchor", "position" },
                            true,
                            true,
                            int.MinValue,
                            int.MinValue,
                            out resScreenX,
                            out resScreenY,
                            out resWinX,
                            out resWinY,
                            out resIsScreen,
                            out resAutoScreen);

                        bool useScreenCoords = resolvedPt ? true : (GetBoolParam(p, "is_screen_coords", false) || (!hasWindowCoords && hasScreenCoords));
                        int coordX = resolvedPt ? resScreenX : (useScreenCoords && hasScreenCoords ? GetIntParam(p, "screen_x", 0) : GetIntParam(p, "x", 0));
                        int coordY = resolvedPt ? resScreenY : (useScreenCoords && hasScreenCoords ? GetIntParam(p, "screen_y", 0) : GetIntParam(p, "y", 0));
                        if (resAutoScreen)
                        {
                            extraData["auto_detected_screen_coords"] = true;
                        }

                        Dictionary<string, object> staleCoordErr;
                        if (CheckVisualCoordinateStaleness(targetWindowHwnd, p, useScreenCoords, out staleCoordErr))
                        {
                            sw.Stop();
                            staleCoordErr["action"] = action;
                            staleCoordErr["duration_ms"] = sw.ElapsedMilliseconds;
                            return staleCoordErr;
                        }

                        IntPtr hitChildHwnd = IntPtr.Zero;
                        int winX = 0;
                        int winY = 0;
                        int clientX = 0;
                        int clientY = 0;
                        int screenX = 0;
                        int screenY = 0;
                        Dictionary<string, object> hitUiaInfo = null;

                        if (forceForegroundFallback || GetBoolParam(p, "atomic_physical", false) || _physicalScopeDepth > 0 || hasStepModifiers || holdMs > 0)
                        {
                            NativeMethods.RECT wrc;
                            NativeMethods.GetWindowRect(targetWindowHwnd, out wrc);
                            screenX = useScreenCoords ? coordX : (wrc.Left + coordX);
                            screenY = useScreenCoords ? coordY : (wrc.Top + coordY);
                            winX = screenX - wrc.Left;
                            winY = screenY - wrc.Top;
                            long wArea = (long)Math.Max(1, wrc.Right - wrc.Left) * (long)Math.Max(1, wrc.Bottom - wrc.Top);
                            hitChildHwnd = ResolveChildWindowAtScreenPoint(targetWindowHwnd, screenX, screenY, wArea);
                            NativeMethods.POINT ptCli = new NativeMethods.POINT();
                            ptCli.X = screenX;
                            ptCli.Y = screenY;
                            NativeMethods.ScreenToClient(hitChildHwnd, ref ptCli);
                            clientX = ptCli.X;
                            clientY = ptCli.Y;
                            ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, IntPtr.Zero, action, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                            usedPhysicalClickFallback = ok;
                        }
                        else
                        {
                            ok = ExecuteCoordinateClick(
                                targetWindowHwnd,
                                action,
                                coordX,
                                coordY,
                                useScreenCoords,
                                out hitChildHwnd,
                                out winX,
                                out winY,
                                out clientX,
                                out clientY,
                                out screenX,
                                out screenY,
                                out methodUsed,
                                out hitUiaInfo);

                            if (allowPhysicalFallback && (!ok || (hitUiaInfo == null && IsLikelyNonPostMessageWindow(hitChildHwnd)) || (IsShellTrayOrOverflowWindow(targetWindowHwnd) && (action == "right_click_at" || action == "middle_click_at" || IsLikelyNonPostMessageWindow(hitChildHwnd)))))
                            {
                                bool strictBg = GetBoolParam(p, "strict_background", false);
                                string synthMethod;
                                bool synthFocusChanged;
                                if (!IsShellTrayOrOverflowWindow(targetWindowHwnd) &&
                                    TrySyntheticPointerClick(targetWindowHwnd, screenX, screenY, action, out synthMethod, out synthFocusChanged))
                                {
                                    ok = true;
                                    methodUsed = synthMethod;
                                    extraData["synthetic_pointer_used"] = true;
                                }
                                else if (strictBg)
                                {
                                    ok = false;
                                    methodUsed = "StrictBackground_Unavailable";
                                    extraData["error_code"] = "BACKGROUND_UNAVAILABLE";
                                    extraData["error"] = "Background click unavailable (window occluded or requires foreground) and strict_background=true was set.";
                                    extraData["recovery_hint"] = "Rimuovi strict_background:true per consentire l'escalation controllata L2, oppure porta la finestra in una zona non occlusa.";
                                }
                                else
                                {
                                    ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, IntPtr.Zero, action, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                    usedPhysicalClickFallback = ok;
                                }
                            }
                        }

                        extraData["hwnd"] = FormatHwnd(targetWindowHwnd);
                        extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                        extraData["window_x"] = winX;
                        extraData["window_y"] = winY;
                        extraData["client_x"] = clientX;
                        extraData["client_y"] = clientY;
                        extraData["screen_x"] = screenX;
                        extraData["screen_y"] = screenY;
                        if (hitUiaInfo != null)
                        {
                            foreach (KeyValuePair<string, object> kv in hitUiaInfo)
                            {
                                extraData[kv.Key] = kv.Value;
                            }
                        }
                    }
                    else if (isDragAndDrop)
                    {
                        ok = ExecuteDragAndDrop(targetWindowHwnd, p, before, out methodUsed, out telemetryReason, extraData);
                        if (!ok && IsPanicStopRequested())
                        {
                            sw.Stop();
                            return BuildAbortedResponse(action, targetWindowHwnd, before, sw.ElapsedMilliseconds);
                        }
                    }
                    else if (isMouseWheel)
                    {
                        ok = ExecuteMouseWheel(targetWindowHwnd, p, before, out methodUsed, out telemetryReason, extraData);
                    }
                    else
                    {
                        IntPtr elHwnd = el != IntPtr.Zero ? UiaCom.GetElementNativeHwnd(el) : IntPtr.Zero;
                        if (elHwnd == IntPtr.Zero && cachedEntry != null && cachedEntry.NativeHwnd != IntPtr.Zero)
                        {
                            elHwnd = cachedEntry.NativeHwnd;
                        }

                        for (int iconicRetryAttempt = 0; iconicRetryAttempt < 2; iconicRetryAttempt++)
                        {
                        if (action == "read" || action == "read_value")
                        {
                            int elCt = UiaCom.GetElementControlType(el);
                            string elName = UiaCom.GetElementName(el);
                            string elRole = UiaCom.ControlTypeIdToRole(elCt);
                            string elAutoId = UiaCom.GetElementAutomationId(el);
                            string val = null;
                            List<string> pats = InspectElementPatterns(el, elCt, elName, true, out val);
                            string win32Txt = elHwnd != IntPtr.Zero ? NativeMethods.GetControlWin32Text(elHwnd) : "";

                            if (!string.IsNullOrEmpty(elName)) extraData["name"] = elName;
                            if (!string.IsNullOrEmpty(elAutoId)) extraData["automation_id"] = elAutoId;
                            if (!string.IsNullOrEmpty(elRole)) extraData["role"] = elRole;
                            if (!string.IsNullOrEmpty(val)) extraData["value"] = val;
                            if (pats.Count > 0) extraData["patterns"] = pats;
                            if (!string.IsNullOrEmpty(win32Txt)) extraData["win32_text"] = win32Txt;
                            ok = true;
                            methodUsed = action == "read_value" ? "UIA_ReadValue" : "UIA_ReadProperties";
                        }
                        else if (isSendKeysPost)
                        {
                            IntPtr postHwnd = (elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd)) ? elHwnd : targetWindowHwnd;
                            bool pressEnter = GetBoolParam(p, "press_enter", false);
                            bool pressEsc = GetBoolParam(p, "press_esc", false);
                            int charDelayMs = GetIntParam(p, "char_delay_ms", 0);
                            bool clearFirst = GetBoolParam(p, "clear_first", false);
                            bool literalKeys = GetBoolParam(p, "literal_keys", false);
                            if (forceForegroundFallback)
                            {
                                ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, pressEnter, p, before, out methodUsed, out telemetryReason);
                            }
                            else
                            {
                                bool handledByValuePattern = false;
                                if (el != IntPtr.Zero && elHwnd == IntPtr.Zero && !pressEnter && !pressEsc && charDelayMs == 0 &&
                                    !literalKeys && !ContainsSpecialKeyTokens(valueStr) &&
                                    (!p.ContainsKey("clear_first") || clearFirst))
                                {
                                    int elCtType = UiaCom.GetElementControlType(el);
                                    string preTypeVal = "";
                                    bool hasPreTypeVal = (elCtType == 50004 || elCtType == 50003) && TryUiaGetValue(el, out preTypeVal);
                                    UiaCom.TryElementSetFocus(el);
                                    if (TryUiaSetValue(el, valueStr, out methodUsed))
                                    {
                                        bool valueApplied = true;
                                        if (elCtType == 50004 || elCtType == 50003)
                                        {
                                            string postTypeVal;
                                            if (WaitForElementValueReflect(el, preTypeVal, valueStr, hasPreTypeVal, 120, false, out postTypeVal) &&
                                                !string.Equals(postTypeVal, valueStr ?? "", StringComparison.Ordinal) &&
                                                hasPreTypeVal && string.Equals(postTypeVal, preTypeVal, StringComparison.Ordinal))
                                            {
                                                valueApplied = false;
                                            }
                                        }
                                        if (valueApplied)
                                        {
                                            ok = true;
                                            handledByValuePattern = true;
                                            extraData["uia_set_focus"] = true;
                                            extraData["typed_length"] = valueStr != null ? valueStr.Length : 0;
                                        }
                                    }
                                }

                                if (!handledByValuePattern)
                                {
                                    if (el != IntPtr.Zero && elHwnd == IntPtr.Zero)
                                    {
                                        PrepareWindowlessElementForTyping(el, targetWindowHwnd, clearFirst, allowPhysicalFallback, p, before, extraData);
                                    }
                                    else if (clearFirst && elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd))
                                    {
                                        string clearMethod;
                                        TryWin32SetText(el, elHwnd, "", out clearMethod);
                                    }

                                    bool escSuppressed;
                                    ok = TryWin32PostKeys(postHwnd, valueStr, pressEnter, pressEsc, charDelayMs, out methodUsed, out escSuppressed);
                                    extraData["posted_hwnd"] = FormatHwnd(postHwnd);
                                    extraData["typed_length"] = valueStr != null ? valueStr.Length : 0;
                                    if (pressEnter) extraData["press_enter"] = true;
                                    if (escSuppressed) extraData["esc_hook_suppressed"] = true;
                                    if ((!ok || IsLikelyNonPostMessageWindow(postHwnd)) && allowPhysicalFallback)
                                    {
                                        ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, pressEnter, p, before, out methodUsed, out telemetryReason);
                                    }
                                }
                            }
                        }
                        else if (action == "double_click" || action == "right_click" || action == "middle_click")
                        {
                            string coordMode = action == "right_click"
                                ? "right_click_at"
                                : (action == "middle_click" ? "middle_click_at" : "double_click_at");
                            if (forceForegroundFallback || hasStepModifiers || holdMs > 0 ||
                                (IsShellTrayOrOverflowWindow(targetWindowHwnd) && allowPhysicalFallback))
                            {
                                ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, coordMode, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                usedPhysicalClickFallback = ok;
                            }
                            else
                            {
                                NativeMethods.RECT elRc = el != IntPtr.Zero ? UiaCom.GetElementBounds(el) : new NativeMethods.RECT();
                                if (elRc.Right > elRc.Left && elRc.Bottom > elRc.Top)
                                {
                                    int elCtClick = UiaCom.GetElementControlType(el);
                                    int cx = (action == "double_click" && elCtClick == 50031)
                                        ? ComputeSplitButtonPrimaryX(elRc)
                                        : ((elRc.Left + elRc.Right) / 2);
                                    int cy = (elRc.Top + elRc.Bottom) / 2;

                                    IntPtr hitChildHwnd;
                                    int winX, winY, clientX, clientY, screenX, screenY;
                                    Dictionary<string, object> hitUiaInfo;
                                    ok = ExecuteCoordinateClick(
                                        targetWindowHwnd,
                                        coordMode,
                                        cx,
                                        cy,
                                        true,
                                        out hitChildHwnd,
                                        out winX,
                                        out winY,
                                        out clientX,
                                        out clientY,
                                        out screenX,
                                        out screenY,
                                        out methodUsed,
                                        out hitUiaInfo);

                                    extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                                    extraData["window_x"] = winX;
                                    extraData["window_y"] = winY;
                                    extraData["client_x"] = clientX;
                                    extraData["client_y"] = clientY;
                                    extraData["screen_x"] = screenX;
                                    extraData["screen_y"] = screenY;

                                    if (allowPhysicalFallback && (!ok || IsLikelyNonPostMessageWindow(hitChildHwnd)))
                                    {
                                        bool strictBg = GetBoolParam(p, "strict_background", false);
                                        string synthMethod;
                                        bool synthFocusChanged;
                                        if (TrySyntheticPointerClick(targetWindowHwnd, screenX, screenY, coordMode, out synthMethod, out synthFocusChanged))
                                        {
                                            ok = true;
                                            methodUsed = synthMethod;
                                            extraData["synthetic_pointer_used"] = true;
                                        }
                                        else if (strictBg)
                                        {
                                            ok = false;
                                            methodUsed = "StrictBackground_Unavailable";
                                            extraData["error_code"] = "BACKGROUND_UNAVAILABLE";
                                            extraData["error"] = "Background click unavailable (window occluded or requires foreground) and strict_background=true was set.";
                                            extraData["recovery_hint"] = "Rimuovi strict_background:true per consentire l'escalation controllata L2.";
                                        }
                                        else
                                        {
                                            ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, coordMode, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                            usedPhysicalClickFallback = ok;
                                        }
                                    }
                                }
                                else if (allowPhysicalFallback)
                                {
                                    ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, coordMode, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                    usedPhysicalClickFallback = ok;
                                }
                            }
                        }
                        else if (action == "invoke" || action == "msaa_default_action" || action == "win32_click")
                        {
                            if (forceForegroundFallback || (rawAction == "click" && GetBoolParam(p, "atomic_physical", false)) || hasStepModifiers || holdMs > 0)
                            {
                                ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, action, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                usedPhysicalClickFallback = ok;
                            }
                            else if (action == "invoke")
                            {
                                int elCtInvoke = el != IntPtr.Zero ? UiaCom.GetElementControlType(el) : 0;
                                if (elCtInvoke == 50031)
                                {
                                    ok = TryInvokeSplitButton(
                                        el,
                                        elHwnd,
                                        targetWindowHwnd,
                                        useMsaaFallback,
                                        useWin32Fallback,
                                        allowPhysicalFallback,
                                        p,
                                        before,
                                        out methodUsed,
                                        out telemetryReason,
                                        extraData);
                                }
                                else
                                {
                                    if (elCtInvoke == 50007)
                                    {
                                        ok = TryUiaSelectionItem(el, "select", out methodUsed);
                                        if (!ok)
                                        {
                                            ok = TryUiaInvoke(el, out methodUsed);
                                        }
                                    }
                                    else
                                    {
                                        ok = TryUiaInvoke(el, out methodUsed);
                                        if (!ok)
                                        {
                                            ok = TryUiaSelectionItem(el, "select", out methodUsed);
                                        }
                                    }
                                    if (!ok)
                                    {
                                        ok = TryUiaToggle(el, out methodUsed);
                                    }
                                    bool blockedBlindMsaaInvoke = false;
                                    if (!ok && useMsaaFallback)
                                    {
                                        if (ShouldBlockBlindMsaaDefaultAction(elCtInvoke, elHwnd, targetWindowHwnd))
                                        {
                                            blockedBlindMsaaInvoke = true;
                                        }
                                        else
                                        {
                                            ok = TryMsaaDefaultAction(el, out methodUsed);
                                        }
                                    }
                                    if (!ok && useWin32Fallback)
                                    {
                                        ok = TryWin32Click(el, elHwnd, targetWindowHwnd, out methodUsed);
                                    }
                                    if (ok && IsWin32TrackingMenuWindow(targetWindowHwnd))
                                    {
                                        Thread.Sleep(35);
                                        if (NativeMethods.IsWindow(targetWindowHwnd) && NativeMethods.IsWindowVisible(targetWindowHwnd) &&
                                            (allowPhysicalFallback || !hasExplicitAllowFg))
                                        {
                                            string fbMethod;
                                            string fbReason;
                                            List<Dictionary<string, object>> fbSpawned;
                                            if (InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, action, p, before, extraData, inBatch, out fbMethod, out fbReason, out fbSpawned))
                                            {
                                                methodUsed = fbMethod;
                                                telemetryReason = fbReason;
                                                if (fbSpawned != null) preDetectedSpawned = fbSpawned;
                                                usedPhysicalClickFallback = true;
                                            }
                                        }
                                    }
                                    if (!ok && allowPhysicalFallback)
                                    {
                                        bool strictBg = GetBoolParam(p, "strict_background", false);
                                        bool synthOk = false;
                                        if (el != IntPtr.Zero && !IsWin32TrackingMenuWindow(targetWindowHwnd))
                                        {
                                            NativeMethods.RECT elRcSynth = UiaCom.GetElementBounds(el);
                                            if (elRcSynth.Right > elRcSynth.Left && elRcSynth.Bottom > elRcSynth.Top)
                                            {
                                                int scx = (elRcSynth.Left + elRcSynth.Right) / 2;
                                                int scy = (elRcSynth.Top + elRcSynth.Bottom) / 2;
                                                string synthMethod;
                                                bool synthFocusChanged;
                                                if (TrySyntheticPointerClick(targetWindowHwnd, scx, scy, "click_at", out synthMethod, out synthFocusChanged))
                                                {
                                                    ok = true;
                                                    synthOk = true;
                                                    methodUsed = synthMethod;
                                                    extraData["synthetic_pointer_used"] = true;
                                                }
                                            }
                                        }
                                        if (!synthOk)
                                        {
                                            if (strictBg)
                                            {
                                                ok = false;
                                                methodUsed = "StrictBackground_Unavailable";
                                                extraData["error_code"] = "BACKGROUND_UNAVAILABLE";
                                                extraData["error"] = "Background invoke unavailable and strict_background=true was set.";
                                                extraData["recovery_hint"] = "Rimuovi strict_background:true per consentire l'escalation controllata L2.";
                                            }
                                            else
                                            {
                                                ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, action, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                                usedPhysicalClickFallback = ok;
                                            }
                                        }
                                    }
                                    if (!ok && blockedBlindMsaaInvoke)
                                    {
                                        SetVirtualizedMsaaBlockedError(elCtInvoke, extraData, out errorDetail);
                                    }
                                }
                            }
                            else if (action == "msaa_default_action")
                            {
                                ok = TryMsaaDefaultAction(el, out methodUsed);
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, action, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                    usedPhysicalClickFallback = ok;
                                }
                            }
                            else
                            {
                                ok = TryWin32Click(el, elHwnd, targetWindowHwnd, out methodUsed);
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = InvokePhysicalClickFallbackFromAction(targetWindowHwnd, el, action, p, before, extraData, inBatch, out methodUsed, out telemetryReason, out preDetectedSpawned);
                                    usedPhysicalClickFallback = ok;
                                }
                            }
                        }
                        else if (action == "set_value" || action == "msaa_set_value" || action == "win32_set_text")
                        {
                            bool pressEnterSet = GetBoolParam(p, "press_enter", false);
                            if (forceForegroundFallback)
                            {
                                ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, pressEnterSet, p, before, out methodUsed, out telemetryReason);
                            }
                            else if (action == "set_value")
                            {
                                int elCtSet = el != IntPtr.Zero ? UiaCom.GetElementControlType(el) : 0;
                                string preSetVal = "";
                                bool hasPreSetVal = (el != IntPtr.Zero && elHwnd == IntPtr.Zero && (elCtSet == 50004 || elCtSet == 50003)) &&
                                                    TryUiaGetValue(el, out preSetVal);
                                bool usedPostKeysFallback = false;

                                ok = TryUiaSetValue(el, valueStr, out methodUsed);
                                if (ok && el != IntPtr.Zero && elHwnd == IntPtr.Zero && (elCtSet == 50004 || elCtSet == 50003))
                                {
                                    string postSetVal;
                                    if (WaitForElementValueReflect(el, preSetVal, valueStr, hasPreSetVal, 120, false, out postSetVal) &&
                                        !string.Equals(postSetVal, valueStr ?? "", StringComparison.Ordinal) &&
                                        hasPreSetVal && string.Equals(postSetVal, preSetVal, StringComparison.Ordinal))
                                    {
                                        ok = false;
                                    }
                                }
                                if (ok && pressEnterSet)
                                {
                                    if (el != IntPtr.Zero && elHwnd == IntPtr.Zero)
                                    {
                                        PrepareWindowlessElementForTyping(el, targetWindowHwnd, false, allowPhysicalFallback, p, before, extraData);
                                    }
                                    IntPtr enterHwnd = (elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd)) ? elHwnd : targetWindowHwnd;
                                    bool escSup;
                                    string enterMethod;
                                    TryWin32PostKeys(enterHwnd, "", true, false, 0, out enterMethod, out escSup);
                                    extraData["press_enter"] = true;
                                }
                                if (!ok && useMsaaFallback)
                                {
                                    ok = TryMsaaSetValue(el, valueStr, out methodUsed);
                                    if (ok && el != IntPtr.Zero && elHwnd == IntPtr.Zero && (elCtSet == 50004 || elCtSet == 50003))
                                    {
                                        string postMsaaVal;
                                        if (WaitForElementValueReflect(el, preSetVal, valueStr, hasPreSetVal, 120, false, out postMsaaVal) &&
                                            !string.Equals(postMsaaVal, valueStr ?? "", StringComparison.Ordinal) &&
                                            hasPreSetVal && string.Equals(postMsaaVal, preSetVal, StringComparison.Ordinal))
                                        {
                                            ok = false;
                                        }
                                    }
                                    if (ok && pressEnterSet)
                                    {
                                        if (el != IntPtr.Zero && elHwnd == IntPtr.Zero)
                                        {
                                            PrepareWindowlessElementForTyping(el, targetWindowHwnd, false, allowPhysicalFallback, p, before, extraData);
                                        }
                                        IntPtr enterHwnd = (elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd)) ? elHwnd : targetWindowHwnd;
                                        bool escSup;
                                        string enterMethod;
                                        TryWin32PostKeys(enterHwnd, "", true, false, 0, out enterMethod, out escSup);
                                        extraData["press_enter"] = true;
                                    }
                                }
                                if (!ok && useWin32Fallback)
                                {
                                    ok = TryWin32SetText(el, elHwnd, valueStr, out methodUsed);
                                    if (!ok && el != IntPtr.Zero && elHwnd == IntPtr.Zero)
                                    {
                                        PrepareWindowlessElementForTyping(el, targetWindowHwnd, GetBoolParam(p, "clear_first", true), allowPhysicalFallback, p, before, extraData);
                                        bool escSup;
                                        ok = TryWin32PostKeys(targetWindowHwnd, valueStr, pressEnterSet, false, 0, out methodUsed, out escSup);
                                        usedPostKeysFallback = true;
                                        extraData["posted_hwnd"] = FormatHwnd(targetWindowHwnd);
                                        extraData["typed_length"] = valueStr != null ? valueStr.Length : 0;
                                        if (pressEnterSet) extraData["press_enter"] = true;
                                    }
                                }
                                if ((!ok || (usedPostKeysFallback && IsLikelyNonPostMessageWindow(targetWindowHwnd))) && allowPhysicalFallback)
                                {
                                    ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, pressEnterSet, p, before, out methodUsed, out telemetryReason);
                                }
                            }
                            else if (action == "msaa_set_value")
                            {
                                ok = TryMsaaSetValue(el, valueStr, out methodUsed);
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, pressEnterSet, p, before, out methodUsed, out telemetryReason);
                                }
                            }
                            else
                            {
                                ok = TryWin32SetText(el, elHwnd, valueStr, out methodUsed);
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, pressEnterSet, p, before, out methodUsed, out telemetryReason);
                                }
                            }
                        }
                        else if (action == "toggle")
                        {
                            if (forceForegroundFallback)
                            {
                                ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, false, p, before, out methodUsed, out telemetryReason);
                            }
                            else
                            {
                                int elCtToggle = el != IntPtr.Zero ? UiaCom.GetElementControlType(el) : 0;
                                bool blockedBlindMsaaToggle = false;
                                ok = TryUiaToggle(el, out methodUsed);
                                if (!ok && useMsaaFallback)
                                {
                                    if (ShouldBlockBlindMsaaDefaultAction(elCtToggle, elHwnd, targetWindowHwnd))
                                    {
                                        blockedBlindMsaaToggle = true;
                                    }
                                    else
                                    {
                                        ok = TryMsaaDefaultAction(el, out methodUsed);
                                    }
                                }
                                if (!ok && useWin32Fallback)
                                {
                                    ok = TryWin32Click(el, elHwnd, targetWindowHwnd, out methodUsed);
                                }
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, false, p, before, out methodUsed, out telemetryReason);
                                }
                                if (!ok && blockedBlindMsaaToggle)
                                {
                                    SetVirtualizedMsaaBlockedError(elCtToggle, extraData, out errorDetail);
                                }
                            }
                        }
                        else if (action == "select" || action == "add_to_selection" || action == "remove_from_selection")
                        {
                            if (forceForegroundFallback)
                            {
                                ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, false, p, before, out methodUsed, out telemetryReason);
                            }
                            else
                            {
                                ok = TryUiaSelectionItem(el, action, out methodUsed);
                                if (!ok && useMsaaFallback)
                                {
                                    ok = TryMsaaSelect(el, out methodUsed);
                                }
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, false, p, before, out methodUsed, out telemetryReason);
                                }
                            }
                        }
                        else if (action == "expand" || action == "collapse")
                        {
                            if (forceForegroundFallback)
                            {
                                ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, false, p, before, out methodUsed, out telemetryReason);
                            }
                            else
                            {
                                int elCtExpand = el != IntPtr.Zero ? UiaCom.GetElementControlType(el) : 0;
                                bool blockedBlindMsaaExpand = false;
                                ok = TryUiaExpandCollapse(el, action == "expand", out methodUsed);
                                if (!ok && useMsaaFallback)
                                {
                                    if (ShouldBlockBlindMsaaDefaultAction(elCtExpand, elHwnd, targetWindowHwnd))
                                    {
                                        blockedBlindMsaaExpand = true;
                                    }
                                    else
                                    {
                                        ok = TryMsaaDefaultAction(el, out methodUsed);
                                    }
                                }
                                if (!ok && allowPhysicalFallback)
                                {
                                    ok = ExecuteControlledForegroundFallback(targetWindowHwnd, el, action, valueStr, false, p, before, out methodUsed, out telemetryReason);
                                }
                                if (!ok && blockedBlindMsaaExpand)
                                {
                                    SetVirtualizedMsaaBlockedError(elCtExpand, extraData, out errorDetail);
                                }
                            }
                        }
                        else if (action == "scroll")
                        {
                            ok = TryUiaScroll(el, p, out methodUsed, extraData);
                            if (!ok && useWin32Fallback)
                            {
                                ok = ExecuteMouseWheel(targetWindowHwnd, p, before, out methodUsed, out telemetryReason, extraData);
                            }
                        }
                        else if (action == "focus")
                        {
                            if (_focusTelemetry != null)
                            {
                                _focusTelemetry.ClearLaunchBackgroundGuard();
                            }
                            ok = el != IntPtr.Zero && UiaCom.TryElementSetFocus(el);
                            methodUsed = ok ? "UIA_SetFocus" : "None";
                        }
                        else
                        {
                            throw new ArgumentException("Unsupported cu_run action type: " + action);
                        }

                        if (!ok &&
                            iconicRetryAttempt == 0 &&
                            (action == "invoke" || action == "toggle" || action == "select" ||
                             action == "add_to_selection" || action == "remove_from_selection" ||
                             action == "set_value" || action == "expand" || action == "collapse" ||
                             action == "msaa_default_action" || action == "win32_click" ||
                             action == "msaa_set_value" || action == "win32_set_text" ||
                             action == "scroll" || action == "focus") &&
                            targetWindowHwnd != IntPtr.Zero &&
                            NativeMethods.IsWindow(targetWindowHwnd) &&
                            NativeMethods.IsIconic(targetWindowHwnd) &&
                            GetBoolParam(p, "auto_restore_minimized", true))
                        {
                            EnsureWindowRestoredIfMinimized(targetWindowHwnd, action, p);
                            Thread.Sleep(80);
                            autoUnminimized = true;
                            if (p != null) p["_target_was_iconic"] = true;
                            errorDetail = null;
                            continue;
                        }
                        break;
                        }
                    }

                    if (!ok && errorDetail == null)
                    {
                        errorDetail = "Action '" + action + "' could not be executed via supported background patterns.";
                    }
                    else if (ok)
                    {
                        if (el != IntPtr.Zero)
                        {
                            actionPostElState = CapturePostElementState(el, actionPreState, action);
                        }
                        if (action == "set_value" && !string.IsNullOrEmpty(valueStr) && el != IntPtr.Zero &&
                            actionPreState != null && actionPreState.HasBeforeValue)
                        {
                            string postCheckVal = (actionPostElState != null && actionPostElState.HasAfterValue)
                                ? actionPostElState.AfterValue
                                : null;
                            if (postCheckVal == null)
                            {
                                TryReadElementValueFast(el, out postCheckVal);
                            }
                            if (postCheckVal != null &&
                                string.Equals(postCheckVal, actionPreState.BeforeValue, StringComparison.Ordinal) &&
                                !string.Equals(postCheckVal, valueStr, StringComparison.Ordinal))
                            {
                                string refreshedVal;
                                IntPtr postElNativeHwnd = UiaCom.GetElementNativeHwnd(el);
                                if (WaitForElementValueReflect(el, actionPreState.BeforeValue, valueStr, true, (postElNativeHwnd == IntPtr.Zero ? 120 : 60), true, out refreshedVal) &&
                                    refreshedVal != null)
                                {
                                    postCheckVal = refreshedVal;
                                    if (actionPostElState == null)
                                    {
                                        actionPostElState = new ActionPostElementState();
                                    }
                                    actionPostElState.HasAfterValue = true;
                                    actionPostElState.AfterValue = refreshedVal;
                                }
                            }
                            if (postCheckVal != null &&
                                string.Equals(postCheckVal, actionPreState.BeforeValue, StringComparison.Ordinal) &&
                                !string.Equals(postCheckVal, valueStr, StringComparison.Ordinal))
                            {
                                setValueNoVisibleChange = true;
                            }
                        }
                    }
                }
                finally
                {
                    if (releaseEl)
                    {
                        UiaCom.SafeRelease(ref el);
                    }
                }

                List<Dictionary<string, object>> spawnedWindows = null;
                if (usedPhysicalClickFallback)
                {
                    spawnedWindows = preDetectedSpawned;
                }
                else if (trackPopupSpawn && ok && !(inBatch && hasStepModifiers && !useCrossPidPopup) && (useCrossPidPopup || targetPid > 0 || secondaryPid > 0))
                {
                    bool targetStillExists = (targetWindowHwnd == IntPtr.Zero || NativeMethods.IsWindow(targetWindowHwnd));
                    if (targetStillExists)
                    {
                        bool keepPopupOpen = GetBoolParam(p, "keep_popup_open", true);
                        int maxPolls = keepPopupOpen ? 3 : (useCrossPidPopup ? 3 : 2);
                        int pollDelayMs = 60;
                        for (int pollIdx = 0; pollIdx < maxPolls; pollIdx++)
                        {
                            Thread.Sleep(pollDelayMs);
                            if (targetWindowHwnd != IntPtr.Zero && !NativeMethods.IsWindow(targetWindowHwnd))
                            {
                                spawnedWindows = null;
                                break;
                            }
                            if (useCrossPidPopup)
                            {
                                List<Dictionary<string, object>> afterAll = GetVisibleTopLevelWindowsAll(true);
                                spawnedWindows = ComputeSpawnedWindows(beforeWindows, afterAll, targetWindowHwnd);
                            }
                            else
                            {
                                if (targetPid > 0)
                                {
                                    List<Dictionary<string, object>> afterWindows = GetVisibleTopLevelWindowsByPid((int)targetPid);
                                    spawnedWindows = ComputeSpawnedWindows(beforeWindows, afterWindows, targetWindowHwnd);
                                }
                                if (secondaryPid > 0)
                                {
                                    List<Dictionary<string, object>> afterSec = GetVisibleTopLevelWindowsByPid(secondaryPid);
                                    List<Dictionary<string, object>> secSpawned = ComputeSpawnedWindows(beforeSecondaryWindows, afterSec, targetWindowHwnd);
                                    if (secSpawned.Count > 0)
                                    {
                                        if (spawnedWindows == null)
                                        {
                                            spawnedWindows = secSpawned;
                                        }
                                        else
                                        {
                                            HashSet<long> existingHwnds = new HashSet<long>();
                                            for (int si = 0; si < spawnedWindows.Count; si++)
                                            {
                                                IntPtr eh = ExtractWindowHwndFromDict(spawnedWindows[si]);
                                                if (eh != IntPtr.Zero) existingHwnds.Add(eh.ToInt64());
                                            }
                                            for (int si = 0; si < secSpawned.Count; si++)
                                            {
                                                IntPtr sh = ExtractWindowHwndFromDict(secSpawned[si]);
                                                if (sh != IntPtr.Zero && existingHwnds.Add(sh.ToInt64()))
                                                {
                                                    spawnedWindows.Add(secSpawned[si]);
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // Also detect genuinely new cross-PID dialog/popup that became foreground (ignore pre-existing visible windows)
                            IntPtr fgNow = NativeMethods.GetForegroundWindow();
                            bool fgWasAlreadyVisible = beforeAllVisibleHwnds != null && beforeAllVisibleHwnds.Contains(fgNow.ToInt64());
                            bool fgShifted = fgNow != IntPtr.Zero &&
                                             fgNow != targetWindowHwnd &&
                                             (before == null || fgNow != before.ForegroundHwnd) &&
                                             !fgWasAlreadyVisible &&
                                             NativeMethods.IsWindow(fgNow) &&
                                             NativeMethods.IsWindowVisible(fgNow) &&
                                             !IsWindowAntigravity(fgNow);
                            if (fgShifted)
                            {
                                bool alreadyInSpawned = false;
                                if (spawnedWindows != null)
                                {
                                    for (int si = 0; si < spawnedWindows.Count; si++)
                                    {
                                        if (ExtractWindowHwndFromDict(spawnedWindows[si]) == fgNow)
                                        {
                                            alreadyInSpawned = true;
                                            break;
                                        }
                                    }
                                }
                                if (!alreadyInSpawned)
                                {
                                    if (spawnedWindows == null) spawnedWindows = new List<Dictionary<string, object>>();
                                    spawnedWindows.Add(BuildWindowBriefDict(fgNow));
                                }
                            }

                            if (spawnedWindows != null && spawnedWindows.Count > 0)
                            {
                                break;
                            }
                        }
                    }
                }

                string effectiveRefId = (cachedEntry != null && !string.IsNullOrEmpty(cachedEntry.RefId)) ? cachedEntry.RefId : refId;
                bool snapshotAfter = !inBatch && GetBoolParam(p, "snapshot_after", false);
                bool screenshotAfter = !inBatch && GetBoolParam(p, "screenshot_after", false);
                Dictionary<string, object> snapAfterRes = null;
                Dictionary<string, object> screenshotAfterRes = null;
                Dictionary<string, object> popupSnapRes = null;
                IntPtr newestPopupHwnd = IntPtr.Zero;
                if (!inBatch && spawnedWindows != null && spawnedWindows.Count > 0)
                {
                    newestPopupHwnd = SelectNewestPopupHwnd(spawnedWindows);
                    if (newestPopupHwnd != IntPtr.Zero)
                    {
                        popupSnapRes = BuildPopupSnapshotResult(newestPopupHwnd, p);
                    }
                }
                if (!inBatch && snapshotAfter)
                {
                    if (HasPopulatedPopupNodes(popupSnapRes))
                    {
                        snapAfterRes = BuildPopupRedirectedSnapshotAfterSummary(targetWindowHwnd, popupSnapRes);
                    }
                    else
                    {
                        snapAfterRes = BuildSnapshotAfterResult(p, targetWindowHwnd, effectiveRefId);
                    }
                }
                if (!inBatch && screenshotAfter && targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
                {
                    if (ok && (action == "scroll" || action == "mouse_wheel"))
                    {
                        Thread.Sleep(60);
                    }
                    screenshotAfterRes = CaptureScreenshotAfterResult(p, targetWindowHwnd);
                }

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = ok;
                res["action"] = action;
                if (targetWindowHwnd != IntPtr.Zero)
                {
                    res["hwnd"] = FormatHwnd(targetWindowHwnd);
                }
                if (autoUnminimized)
                {
                    res["auto_unminimized"] = true;
                }
                if (effectiveRefId.Length > 0)
                {
                    res["ref_id"] = effectiveRefId;
                }
                if (!string.IsNullOrEmpty(autoResolvedRefNote))
                {
                    res["auto_resolved_ref"] = autoResolvedRefNote;
                }
                if (!string.IsNullOrEmpty(autoRetargetedDialogHwnd))
                {
                    res["auto_retargeted_dialog_hwnd"] = autoRetargetedDialogHwnd;
                }
                if (setValueNoVisibleChange)
                {
                    res["no_visible_change"] = true;
                    if (!res.ContainsKey("hint"))
                    {
                        res["hint"] = "set_value returned ok but control value did not change; verify focus/read-only state or try atomic_physical typing.";
                    }
                }
                if (!ok && errorDetail != null)
                {
                    res["error"] = errorDetail;
                }
                foreach (KeyValuePair<string, object> kv in extraData)
                {
                    res[kv.Key] = kv.Value;
                }
                if (!ok)
                {
                    if (!res.ContainsKey("error_code") || res["error_code"] == null || res["error_code"].ToString().Length == 0)
                    {
                        if (string.Equals(methodUsed, "FOREGROUND_OR_HITTEST_FAILED", StringComparison.Ordinal))
                        {
                            res["error_code"] = "FOREGROUND_OR_HITTEST_FAILED";
                        }
                        else if (action == "set_value" || action == "msaa_set_value" || action == "win32_set_text")
                        {
                            res["error_code"] = "VALUE_NOT_WRITABLE";
                        }
                        else if (action == "invoke" || action == "toggle" || action == "select" ||
                                 action == "add_to_selection" || action == "remove_from_selection" ||
                                 action == "expand" || action == "collapse" || action == "scroll" ||
                                 action == "msaa_default_action" || action == "win32_click" || action == "focus")
                        {
                            res["error_code"] = "PATTERN_UNSUPPORTED";
                        }
                        else
                        {
                            res["error_code"] = "ACTION_FAILED";
                        }
                    }
                    if (!res.ContainsKey("recovery_hint") || res["recovery_hint"] == null || res["recovery_hint"].ToString().Length == 0)
                    {
                        string ec = res["error_code"].ToString();
                        if (ec == "FOREGROUND_OR_HITTEST_FAILED")
                        {
                            res["recovery_hint"] = "Finestra target non in foreground o occlusa al punto indicato: verifica posizione/stato con cu_observe.";
                        }
                        else if (ec == "VALUE_NOT_WRITABLE")
                        {
                            res["recovery_hint"] = "Campo non scrivibile via UIA ValuePattern: usa click sul rect + keys 'Ctrl+a' + physical_type.";
                        }
                        else if (ec == "PATTERN_UNSUPPORTED")
                        {
                            res["recovery_hint"] = "Pattern UIA non supportato su questo controllo: prova click sulle coordinate del rect o physical_click.";
                        }
                        else
                        {
                            res["recovery_hint"] = "Azione fallita in background: riprova con allow_foreground_fallback:true oppure physical_click/physical_type.";
                        }
                    }
                }
                if (!string.IsNullOrEmpty(telemetryReason))
                {
                    res["reason"] = telemetryReason;
                }
                if (spawnedWindows != null && spawnedWindows.Count > 0)
                {
                    res["spawned_windows"] = spawnedWindows;
                }
                if (snapAfterRes != null)
                {
                    res["snapshot_after"] = snapAfterRes;
                }
                if (screenshotAfterRes != null)
                {
                    res["screenshot_after"] = screenshotAfterRes;
                }
                if (popupSnapRes != null)
                {
                    res["popup_snapshot"] = popupSnapRes;
                }
                if (!inBatch)
                {
                    PromoteBlockingDialogFromChildSnapshots(res);
                }
                if (!inBatch && spawnedWindows != null && spawnedWindows.Count > 0 && newestPopupHwnd != IntPtr.Zero)
                {
                    res["hint"] = "Popup aperto (hwnd=" + FormatHwnd(newestPopupHwnd) + "): invoca direttamente il ref_id desiderato da popup_snapshot con cu_run.";
                }
                if (!inBatch && ok && (spawnedWindows == null || spawnedWindows.Count == 0) && !res.ContainsKey("spawned_windows") && targetWindowHwnd != IntPtr.Zero)
                {
                    if ((action == "invoke" || action == "click" || action == "double_click" || action == "win32_click" || action == "msaa_default_action") &&
                        IsCloseButtonLabel(matchedName, effectiveRefId))
                    {
                        EnrichPostCloseSituation(res, targetWindowHwnd, beforeWindows, p);
                    }
                    else if (!NativeMethods.IsWindow(targetWindowHwnd) ||
                             !NativeMethods.IsWindowVisible(targetWindowHwnd) ||
                             (!NativeMethods.IsIconic(targetWindowHwnd) && NativeMethods.IsWindowCloaked(targetWindowHwnd)))
                    {
                        if (res.ContainsKey("no_visible_change"))
                        {
                            res.Remove("no_visible_change");
                        }
                        if (!res.ContainsKey("hint"))
                        {
                            res["hint"] = "Finestra target chiusa (z_order=-1): chiusura già confermata.";
                        }
                    }
                }

                if (!string.IsNullOrEmpty(matchedName)) res["matched_name"] = matchedName;
                if (!string.IsNullOrEmpty(matchedRole)) res["matched_role"] = matchedRole;

                if (!inBatch && !res.ContainsKey("post_action_alert"))
                {
                    AttachBlockingModalWarning(res, targetWindowHwnd);
                }
                AttachEgressStateDelta(res, actionPreState, targetWindowHwnd, IntPtr.Zero, action, valueStr);
                EvaluatePendingAndCoachGuards(res, actionPreState, actionPostElState, targetWindowHwnd, action, p, valueStr, false, false);

                if (inBatch)
                {
                    res["method_used"] = methodUsed;
                    res["duration_ms"] = sw.ElapsedMilliseconds;
                    IntPtr fgAfter = NativeMethods.GetForegroundWindow();
                    bool stepTargetClosedNoSteal =
                        (before == null || !before.FocusStolenForced) &&
                        ((res.ContainsKey("window_closed") && res["window_closed"] is bool && (bool)res["window_closed"]) ||
                         (targetWindowHwnd != IntPtr.Zero && !NativeMethods.IsWindow(targetWindowHwnd)));
                    bool stepStolen = (before != null && before.FocusStolenForced) ||
                                      (!stepTargetClosedNoSteal && before != null && before.ForegroundHwnd != IntPtr.Zero && fgAfter != IntPtr.Zero && before.ForegroundHwnd != fgAfter);
                    res["focus_stolen"] = stepStolen;
                    if (stepStolen && string.IsNullOrEmpty(telemetryReason))
                    {
                        res["reason"] = "UIA_PATTERN_UNAVAILABLE";
                    }
                }
                else
                {
                    AttachAntiHallucinationTelemetry(res, methodUsed, sw.ElapsedMilliseconds, targetWindowHwnd, before);
                }
                return res;
            }
            finally
            {
                if (!inBatch && !isReadOnlyAction)
                {
                    EndActiveOperation();
                }
            }
        }

        private IntPtr ResolveTopLevelHwndForModalCheck(IntPtr el)
        {
            if (el == IntPtr.Zero) return IntPtr.Zero;
            IntPtr h = UiaCom.GetElementNativeHwnd(el);
            if (h != IntPtr.Zero && NativeMethods.IsWindow(h))
            {
                IntPtr root = NativeMethods.GetAncestor(h, NativeMethods.GA_ROOT);
                return root != IntPtr.Zero ? root : h;
            }
            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            if (walker == IntPtr.Zero) return IntPtr.Zero;
            try
            {
                IntPtr cur = el;
                bool ownsCur = false;
                for (int depth = 0; depth < 12; depth++)
                {
                    IntPtr par = UiaCom.WalkerGetParent(walker, cur);
                    if (ownsCur) UiaCom.SafeRelease(ref cur);
                    if (par == IntPtr.Zero) break;
                    cur = par;
                    ownsCur = true;
                    IntPtr ph = UiaCom.GetElementNativeHwnd(cur);
                    if (ph != IntPtr.Zero && NativeMethods.IsWindow(ph))
                    {
                        IntPtr root = NativeMethods.GetAncestor(ph, NativeMethods.GA_ROOT);
                        return root != IntPtr.Zero ? root : ph;
                    }
                }
                if (ownsCur) UiaCom.SafeRelease(ref cur);
            }
            finally
            {
                UiaCom.SafeRelease(ref walker);
            }
            return IntPtr.Zero;
        }

        private int InvokePatternWithModalTimeout(ref IntPtr pat, int vtableSlot, int timeoutMs, IntPtr targetHwnd, out bool timedOutAsModal)
        {
            timedOutAsModal = false;
            int hrResult = -1;
            bool completed = false;
            ManualResetEventSlim done = new ManualResetEventSlim(false);
            // Transfer COM ownership of pat to the background MTA thread so it is never released
            // while a synchronous modal Invoke() is still blocked in the target process.
            IntPtr patOwned = pat;
            pat = IntPtr.Zero;

            Thread t = new Thread(delegate()
            {
                try
                {
                    hrResult = UiaCom.GetVtableDelegate<UiaCom.ActionOnlyDelegate>(patOwned, vtableSlot)(patOwned);
                }
                catch
                {
                    hrResult = -1;
                }
                finally
                {
                    UiaCom.SafeRelease(ref patOwned);
                    completed = true;
                    try { done.Set(); } catch { }
                }
            });
            t.IsBackground = true;
            t.SetApartmentState(ApartmentState.MTA);
            t.Start();

            if (done.Wait(timeoutMs))
            {
                done.Dispose();
                return hrResult;
            }

            if (!completed)
            {
                bool hasRealModal = targetHwnd != IntPtr.Zero &&
                    (FindBlockingModalDialog(targetHwnd) != IntPtr.Zero || !NativeMethods.IsWindowEnabled(targetHwnd));
                if (hasRealModal)
                {
                    timedOutAsModal = true;
                    return 0;
                }
                timedOutAsModal = false;
                return -1;
            }
            return hrResult;
        }

        private bool TryUiaInvoke(IntPtr el, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_InvokePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = ResolveTopLevelHwndForModalCheck(el);
                bool timedOutAsModal;
                int hr = InvokePatternWithModalTimeout(ref pat, 3, 1500, targetHwnd, out timedOutAsModal);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 1);
                    methodUsed = timedOutAsModal ? "UIA_InvokePattern_AsyncModal" : "UIA_InvokePattern";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryUiaSetValue(IntPtr el, string val, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ValuePatternId);
            if (pat == IntPtr.Zero) return false;
            IntPtr bstr = IntPtr.Zero;
            try
            {
                int isReadOnly = 0;
                UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 5)(pat, out isReadOnly);
                if (isReadOnly != 0) return false;

                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = hasGhost ? ResolveTopLevelHwndForModalCheck(el) : IntPtr.Zero;
                bstr = Marshal.StringToBSTR(val ?? "");
                int hr = UiaCom.GetVtableDelegate<UiaCom.SetBstrValueDelegate>(pat, 3)(pat, bstr);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 4);
                    methodUsed = "UIA_ValuePattern";
                    return true;
                }
                return false;
            }
            finally
            {
                if (bstr != IntPtr.Zero) NativeMethods.SysFreeString(bstr);
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryUiaToggle(IntPtr el, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_TogglePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = hasGhost ? ResolveTopLevelHwndForModalCheck(el) : IntPtr.Zero;
                int hr = UiaCom.GetVtableDelegate<UiaCom.ActionOnlyDelegate>(pat, 3)(pat);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 1);
                    methodUsed = "UIA_TogglePattern";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryUiaSelectionItem(IntPtr el, string mode, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_SelectionItemPatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = hasGhost ? ResolveTopLevelHwndForModalCheck(el) : IntPtr.Zero;
                int slot = mode == "add_to_selection" ? 4 : (mode == "remove_from_selection" ? 5 : 3);
                int hr = UiaCom.GetVtableDelegate<UiaCom.ActionOnlyDelegate>(pat, slot)(pat);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 1);
                    methodUsed = "UIA_SelectionItemPattern";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryUiaExpandCollapse(IntPtr el, bool expand, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ExpandCollapsePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = hasGhost ? ResolveTopLevelHwndForModalCheck(el) : IntPtr.Zero;
                int slot = expand ? 3 : 4;
                int hr = UiaCom.GetVtableDelegate<UiaCom.ActionOnlyDelegate>(pat, slot)(pat);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 1);
                    methodUsed = expand ? "UIA_ExpandPattern" : "UIA_CollapsePattern";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private void AttachSnapshotAfterIfRequested(
            Dictionary<string, object> res,
            Dictionary<string, object> p,
            bool inBatch,
            IntPtr fallbackHwnd)
        {
            if (inBatch || res == null || p == null) return;
            if (!GetBoolParam(p, "snapshot_after", false)) return;
            if (res.ContainsKey("snapshot_after") && res["snapshot_after"] != null) return;
            if (res.ContainsKey("snapshot_skipped_reason") && res["snapshot_skipped_reason"] != null) return;

            IntPtr snapHwnd = ExtractWindowHwndFromDict(res);
            if ((snapHwnd == IntPtr.Zero || !NativeMethods.IsWindow(snapHwnd)) &&
                fallbackHwnd != IntPtr.Zero && NativeMethods.IsWindow(fallbackHwnd))
            {
                snapHwnd = fallbackHwnd;
            }
            if (snapHwnd == IntPtr.Zero || !NativeMethods.IsWindow(snapHwnd))
            {
                IntPtr reqHwnd = ResolveWindowHwnd(p);
                if (reqHwnd != IntPtr.Zero && NativeMethods.IsWindow(reqHwnd))
                {
                    snapHwnd = reqHwnd;
                }
            }
            if (snapHwnd == IntPtr.Zero || !NativeMethods.IsWindow(snapHwnd) || NativeMethods.IsIconic(snapHwnd))
            {
                return;
            }

            Dictionary<string, object> popupSnapRes = res.ContainsKey("popup_snapshot")
                ? AsStringDict(res["popup_snapshot"])
                : null;
            Dictionary<string, object> snapAfterRes;
            if (HasPopulatedPopupNodes(popupSnapRes))
            {
                snapAfterRes = BuildPopupRedirectedSnapshotAfterSummary(snapHwnd, popupSnapRes);
            }
            else
            {
                snapAfterRes = BuildSnapshotAfterResult(p, snapHwnd, GetStepOrReqRefId(p));
            }
            if (snapAfterRes != null)
            {
                res["snapshot_after"] = snapAfterRes;
                PromoteBlockingDialogFromChildSnapshots(res);
            }
        }

        private void AttachScreenshotAfterIfRequested(
            Dictionary<string, object> res,
            Dictionary<string, object> p,
            bool inBatch,
            IntPtr fallbackHwnd)
        {
            if (inBatch || res == null || p == null) return;
            if (!GetBoolParam(p, "screenshot_after", false)) return;
            if (res.ContainsKey("screenshot_after") && res["screenshot_after"] != null) return;

            IntPtr shotHwnd = ExtractWindowHwndFromDict(res);
            if ((shotHwnd == IntPtr.Zero || !NativeMethods.IsWindow(shotHwnd)) &&
                fallbackHwnd != IntPtr.Zero && NativeMethods.IsWindow(fallbackHwnd))
            {
                shotHwnd = fallbackHwnd;
            }
            if (shotHwnd == IntPtr.Zero || !NativeMethods.IsWindow(shotHwnd))
            {
                IntPtr reqHwnd = ResolveWindowHwnd(p);
                if (reqHwnd != IntPtr.Zero && NativeMethods.IsWindow(reqHwnd))
                {
                    shotHwnd = reqHwnd;
                }
            }
            if (shotHwnd != IntPtr.Zero && NativeMethods.IsWindow(shotHwnd))
            {
                res["screenshot_after"] = CaptureScreenshotAfterResult(p, shotHwnd);
            }
        }

        private Dictionary<string, object> CaptureScreenshotAfterResult(Dictionary<string, object> p, IntPtr hwnd)
        {
            try
            {
                Dictionary<string, object> shotParams = new Dictionary<string, object>();
                shotParams["hwnd"] = FormatHwnd(hwnd);
                shotParams["scope"] = "window";
                shotParams["exclude_harness"] = GetExcludeHarnessParam(p, true);
                shotParams["auto_restore_minimized"] = GetBoolParam(p, "auto_restore_minimized", true);
                shotParams["return_compressed_if_needed"] = GetBoolParam(p, "return_compressed_if_needed", true);
                shotParams["max_inline_bytes"] = GetIntParam(p, "max_inline_bytes", 143360);
                if (p != null)
                {
                    if (p.ContainsKey("jpeg_quality") && p["jpeg_quality"] != null)
                    {
                        shotParams["jpeg_quality"] = p["jpeg_quality"];
                    }
                    if (p.ContainsKey("draw_grid") && p["draw_grid"] != null)
                    {
                        shotParams["draw_grid"] = p["draw_grid"];
                    }
                    if (p.ContainsKey("capture_mode") && p["capture_mode"] != null)
                    {
                        shotParams["capture_mode"] = p["capture_mode"];
                    }
                    if (p.ContainsKey("inline_base64_max_bytes") && p["inline_base64_max_bytes"] != null)
                    {
                        shotParams["inline_base64_max_bytes"] = p["inline_base64_max_bytes"];
                    }
                }
                return HandleScreenshot(shotParams);
            }
            catch (Exception shotEx)
            {
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["error"] = shotEx.Message;
                return errRes;
            }
        }

        private static bool IsVirtualizedListItemControlType(int controlType)
        {
            return controlType == 50029 || controlType == 50007 || controlType == 50024;
        }

        private bool ShouldBlockBlindMsaaDefaultAction(int controlType, IntPtr elHwnd, IntPtr targetWindowHwnd)
        {
            if (!IsVirtualizedListItemControlType(controlType)) return false;
            if (elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd) && IsLikelyNonPostMessageWindow(elHwnd)) return true;
            if (targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd) && IsLikelyNonPostMessageWindow(targetWindowHwnd)) return true;
            return false;
        }

        private static void SetVirtualizedMsaaBlockedError(int controlType, Dictionary<string, object> extraData, out string errorDetail)
        {
            string roleName = UiaCom.ControlTypeIdToRole(controlType);
            if (string.IsNullOrEmpty(roleName)) roleName = "ListItem";
            errorDetail = roleName + " on non-Win32 window does not expose InvokePattern/SelectionItemPattern/TogglePattern; blind MSAA DoDefaultAction is disabled for safety.";
            if (extraData != null)
            {
                extraData["error_code"] = "VIRTUALIZED_ITEM_REQUIRES_PHYSICAL_CLICK";
                extraData["recovery_hint"] = roleName + " su finestra non-Win32 non espone InvokePattern/SelectionItemPattern e MSAA DoDefaultAction e disabilitato per sicurezza (rischio item riciclati/no-op): riprova con allow_foreground_fallback:true o atomic_physical:true.";
            }
        }

        private bool TryUiaScroll(IntPtr el, Dictionary<string, object> p, out string methodUsed, Dictionary<string, object> extraData)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ScrollPatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                UiaCom.GetDoubleDelegate getHPercentFn = UiaCom.GetVtableDelegate<UiaCom.GetDoubleDelegate>(pat, 5);
                UiaCom.GetDoubleDelegate getVPercentFn = UiaCom.GetVtableDelegate<UiaCom.GetDoubleDelegate>(pat, 6);
                UiaCom.GetIntDelegate getHScrollableFn = UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 9);
                UiaCom.GetIntDelegate getVScrollableFn = UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 10);

                if (p != null && (p.ContainsKey("scroll_percent_h") || p.ContainsKey("scroll_percent_v")))
                {
                    double ph = GetDoubleParam(p, "scroll_percent_h", -1.0);
                    double pv = GetDoubleParam(p, "scroll_percent_v", -1.0);
                    double preSetH = -1.0;
                    double preSetV = -1.0;
                    bool hasPreSetH = ph >= 0.0 && (getHPercentFn(pat, out preSetH) == 0) && preSetH >= 0.0;
                    bool hasPreSetV = pv >= 0.0 && (getVPercentFn(pat, out preSetV) == 0) && preSetV >= 0.0;
                    bool expectedMoveH = hasPreSetH && Math.Abs(ph - preSetH) >= 0.05;
                    bool expectedMoveV = hasPreSetV && Math.Abs(pv - preSetV) >= 0.05;

                    int hr = UiaCom.GetVtableDelegate<UiaCom.SetScrollPercentDelegate>(pat, 4)(pat, ph, pv);
                    if (hr == 0)
                    {
                        if (expectedMoveH || expectedMoveV)
                        {
                            double postSetH = preSetH;
                            double postSetV = preSetV;
                            bool hasPostSetH = expectedMoveH && (getHPercentFn(pat, out postSetH) == 0) && postSetH >= 0.0;
                            bool hasPostSetV = expectedMoveV && (getVPercentFn(pat, out postSetV) == 0) && postSetV >= 0.0;
                            double dSetH = hasPostSetH ? Math.Abs(postSetH - preSetH) : 0.0;
                            double dSetV = hasPostSetV ? Math.Abs(postSetV - preSetV) : 0.0;
                            if ((hasPostSetH || hasPostSetV) && dSetH < 0.01 && dSetV < 0.01)
                            {
                                if (extraData != null)
                                {
                                    extraData["scroll_no_change"] = true;
                                }
                                return false;
                            }
                        }
                        methodUsed = "UIA_ScrollPattern_SetPercent";
                        return true;
                    }
                }

                bool hasExplicitH = p != null && p.ContainsKey("scroll_horizontal") && p["scroll_horizontal"] != null && p["scroll_horizontal"].ToString().Trim().Length > 0;
                bool hasExplicitV = p != null && p.ContainsKey("scroll_vertical") && p["scroll_vertical"] != null && p["scroll_vertical"].ToString().Trim().Length > 0;
                string direction = GetStringParam(p, "direction", "").Trim().ToLowerInvariant();
                string scrollAmtMode = GetStringParam(p, "scroll_amount", "").Trim().ToLowerInvariant();
                bool useLarge = scrollAmtMode == "large" || scrollAmtMode == "page" ||
                                direction == "page_down" || direction == "page_up" ||
                                direction == "page_left" || direction == "page_right";

                int hAmt;
                int vAmt;
                if (!hasExplicitH && !hasExplicitV && direction.Length > 0)
                {
                    hAmt = UiaCom.ScrollAmount_NoAmount;
                    vAmt = UiaCom.ScrollAmount_NoAmount;
                    if (direction == "down" || direction == "page_down")
                    {
                        vAmt = useLarge ? UiaCom.ScrollAmount_LargeIncrement : UiaCom.ScrollAmount_SmallIncrement;
                    }
                    else if (direction == "up" || direction == "page_up")
                    {
                        vAmt = useLarge ? UiaCom.ScrollAmount_LargeDecrement : UiaCom.ScrollAmount_SmallDecrement;
                    }
                    else if (direction == "right" || direction == "page_right")
                    {
                        hAmt = useLarge ? UiaCom.ScrollAmount_LargeIncrement : UiaCom.ScrollAmount_SmallIncrement;
                    }
                    else if (direction == "left" || direction == "page_left")
                    {
                        hAmt = useLarge ? UiaCom.ScrollAmount_LargeDecrement : UiaCom.ScrollAmount_SmallDecrement;
                    }
                    else
                    {
                        vAmt = UiaCom.ScrollAmount_SmallIncrement;
                    }
                }
                else
                {
                    hAmt = ParseScrollAmount(GetStringParam(p, "scroll_horizontal", "none"));
                    vAmt = ParseScrollAmount(GetStringParam(p, "scroll_vertical", hasExplicitH ? "none" : "small_increment"));
                }

                int rawRepeat = GetIntParam(p, "amount", GetIntParam(p, "repeat", GetIntParam(p, "count", 1)));
                int repeatCount = Math.Max(1, Math.Min(30, rawRepeat));

                UiaCom.ScrollDelegate scrollFn = UiaCom.GetVtableDelegate<UiaCom.ScrollDelegate>(pat, 3);

                bool checkH = (hAmt != UiaCom.ScrollAmount_NoAmount);
                bool checkV = (vAmt != UiaCom.ScrollAmount_NoAmount);

                int hScrollableInt = 0;
                int vScrollableInt = 0;
                bool hasHScrollable = checkH && (getHScrollableFn(pat, out hScrollableInt) == 0);
                bool hasVScrollable = checkV && (getVScrollableFn(pat, out vScrollableInt) == 0);
                bool hBlocked = checkH && hasHScrollable && hScrollableInt == 0;
                bool vBlocked = checkV && hasVScrollable && vScrollableInt == 0;
                if ((checkV && vBlocked && (!checkH || hBlocked)) || (checkH && hBlocked && (!checkV || vBlocked)))
                {
                    if (extraData != null)
                    {
                        extraData["scroll_not_scrollable"] = true;
                    }
                    return false;
                }

                double initialH = -1.0;
                double initialV = -1.0;
                bool hasInitialH = checkH && (getHPercentFn(pat, out initialH) == 0) && initialH >= 0.0;
                bool hasInitialV = checkV && (getVPercentFn(pat, out initialV) == 0) && initialV >= 0.0;
                double prevH = initialH;
                double prevV = initialV;
                bool hasPrevH = hasInitialH;
                bool hasPrevV = hasInitialV;

                int executedSteps = 0;
                int unchangedStreak = 0;
                for (int stepIdx = 0; stepIdx < repeatCount; stepIdx++)
                {
                    int hrScroll = scrollFn(pat, hAmt, vAmt);
                    if (hrScroll != 0)
                    {
                        break;
                    }
                    executedSteps++;

                    if (stepIdx < repeatCount - 1 && (hasPrevH || hasPrevV))
                    {
                        double curH = prevH;
                        double curV = prevV;
                        bool hChanged = false;
                        bool vChanged = false;
                        bool atExtreme = false;
                        if (hasPrevH && getHPercentFn(pat, out curH) == 0 && curH >= 0.0)
                        {
                            hChanged = Math.Abs(curH - prevH) > 0.0001;
                            prevH = curH;
                            if (!hChanged &&
                                (((hAmt == UiaCom.ScrollAmount_SmallIncrement || hAmt == UiaCom.ScrollAmount_LargeIncrement) && curH >= 99.99) ||
                                 ((hAmt == UiaCom.ScrollAmount_SmallDecrement || hAmt == UiaCom.ScrollAmount_LargeDecrement) && curH <= 0.01)))
                            {
                                atExtreme = true;
                            }
                        }
                        if (hasPrevV && getVPercentFn(pat, out curV) == 0 && curV >= 0.0)
                        {
                            vChanged = Math.Abs(curV - prevV) > 0.0001;
                            prevV = curV;
                            if (!vChanged &&
                                (((vAmt == UiaCom.ScrollAmount_SmallIncrement || vAmt == UiaCom.ScrollAmount_LargeIncrement) && curV >= 99.99) ||
                                 ((vAmt == UiaCom.ScrollAmount_SmallDecrement || vAmt == UiaCom.ScrollAmount_LargeDecrement) && curV <= 0.01)))
                            {
                                atExtreme = true;
                            }
                        }
                        if (!hChanged && !vChanged)
                        {
                            unchangedStreak++;
                            if (atExtreme || unchangedStreak >= 2)
                            {
                                break;
                            }
                            Thread.Sleep(5);
                        }
                        else
                        {
                            unchangedStreak = 0;
                        }
                    }
                }

                if (executedSteps > 0)
                {
                    double finalH = initialH;
                    double finalV = initialV;
                    bool hasFinalH = hasInitialH && (getHPercentFn(pat, out finalH) == 0) && finalH >= 0.0;
                    bool hasFinalV = hasInitialV && (getVPercentFn(pat, out finalV) == 0) && finalV >= 0.0;

                    if (hasFinalH || hasFinalV)
                    {
                        double deltaH = hasFinalH ? Math.Abs(finalH - initialH) : 0.0;
                        double deltaV = hasFinalV ? Math.Abs(finalV - initialV) : 0.0;
                        if (deltaH < 0.01 && deltaV < 0.01)
                        {
                            bool atFinalExtreme = false;
                            if (hasFinalH &&
                                (((hAmt == UiaCom.ScrollAmount_SmallIncrement || hAmt == UiaCom.ScrollAmount_LargeIncrement) && finalH >= 99.99) ||
                                 ((hAmt == UiaCom.ScrollAmount_SmallDecrement || hAmt == UiaCom.ScrollAmount_LargeDecrement) && finalH <= 0.01)))
                            {
                                atFinalExtreme = true;
                            }
                            if (hasFinalV &&
                                (((vAmt == UiaCom.ScrollAmount_SmallIncrement || vAmt == UiaCom.ScrollAmount_LargeIncrement) && finalV >= 99.99) ||
                                 ((vAmt == UiaCom.ScrollAmount_SmallDecrement || vAmt == UiaCom.ScrollAmount_LargeDecrement) && finalV <= 0.01)))
                            {
                                atFinalExtreme = true;
                            }
                            if (extraData != null)
                            {
                                extraData["scroll_no_change"] = true;
                                if (atFinalExtreme)
                                {
                                    extraData["scroll_at_extreme"] = true;
                                }
                                if (hasFinalV)
                                {
                                    extraData["scroll_start_v"] = Math.Round(initialV, 2);
                                    extraData["scroll_end_v"] = Math.Round(finalV, 2);
                                }
                                if (hasFinalH)
                                {
                                    extraData["scroll_start_h"] = Math.Round(initialH, 2);
                                    extraData["scroll_end_h"] = Math.Round(finalH, 2);
                                }
                            }
                            return false;
                        }
                        if (extraData != null)
                        {
                            if (hasFinalV)
                            {
                                extraData["scroll_start_v"] = Math.Round(initialV, 2);
                                extraData["scroll_end_v"] = Math.Round(finalV, 2);
                            }
                            if (hasFinalH)
                            {
                                extraData["scroll_start_h"] = Math.Round(initialH, 2);
                                extraData["scroll_end_h"] = Math.Round(finalH, 2);
                            }
                        }
                    }

                    methodUsed = "UIA_ScrollPattern_Scroll";
                    if (extraData != null)
                    {
                        extraData["scroll_steps_executed"] = executedSteps;
                    }
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private int ParseScrollAmount(string s)
        {
            switch ((s ?? "").Trim().ToLowerInvariant())
            {
                case "large_decrement": return UiaCom.ScrollAmount_LargeDecrement;
                case "small_decrement": return UiaCom.ScrollAmount_SmallDecrement;
                case "large_increment": return UiaCom.ScrollAmount_LargeIncrement;
                case "small_increment": return UiaCom.ScrollAmount_SmallIncrement;
                default: return UiaCom.ScrollAmount_NoAmount;
            }
        }

        // --- MSAA LegacyIAccessiblePattern Fallbacks ---
        private bool TryMsaaDefaultAction(IntPtr el, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_LegacyIAccessiblePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = ResolveTopLevelHwndForModalCheck(el);
                bool timedOutAsModal;
                int hr = InvokePatternWithModalTimeout(ref pat, 4, 1500, targetHwnd, out timedOutAsModal);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 1);
                    methodUsed = timedOutAsModal ? "MSAA_LegacyIAccessible_DoDefaultAction_AsyncModal" : "MSAA_LegacyIAccessible_DoDefaultAction";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryMsaaSetValue(IntPtr el, string val, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_LegacyIAccessiblePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = hasGhost ? ResolveTopLevelHwndForModalCheck(el) : IntPtr.Zero;
                int hr = UiaCom.GetVtableDelegate<UiaCom.SetLpwstrValueDelegate>(pat, 5)(pat, val ?? "");
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 4);
                    methodUsed = "MSAA_LegacyIAccessible_SetValue";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private bool TryMsaaSelect(IntPtr el, out string methodUsed)
        {
            methodUsed = "None";
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_LegacyIAccessiblePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                EnsureZeroFocusMode();
                int gx, gy;
                bool hasGhost = TryGetElementScreenCenter(el, IntPtr.Zero, out gx, out gy);
                IntPtr targetHwnd = hasGhost ? ResolveTopLevelHwndForModalCheck(el) : IntPtr.Zero;
                int hr = UiaCom.GetVtableDelegate<UiaCom.PutIntDelegate>(pat, 3)(pat, 2);
                if (hr == 0)
                {
                    if (hasGhost) EmitGhostCursorPulse(targetHwnd, gx, gy, 1);
                    methodUsed = "MSAA_LegacyIAccessible_Select";
                    return true;
                }
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }



        // ====================================================================
        // 6. cu_batch / bg_batch
        // ====================================================================
        private static readonly HashSet<string> NonPhysicalBatchActions = new HashSet<string>(StringComparer.Ordinal)
        {
            "launch_app", "wait_el", "expect", "sleep_ms",
            "find", "grid_get", "observe", "cu_observe",
            "screenshot", "bg_screenshot", "cu_screenshot",
            "read", "read_value",
            "watch", "wait_change", "wait_for", "wait_for_window", "wait_window_closed", "cu_watch",
            "move_window", "resize_window", "window_state", "close_window"
        };

        private bool IsPhysicalBatchStep(Dictionary<string, object> step, Dictionary<string, object> batchParams, IntPtr defaultBatchHwnd)
        {
            if (step == null) return false;
            Dictionary<string, object> copy = new Dictionary<string, object>(step);
            NormalizeActionParams(copy);
            string rawOp = GetStringParam(copy, "action", GetStringParam(copy, "op", GetStringParam(copy, "type", ""))).Trim().ToLowerInvariant();
            if (rawOp == "key_down" || rawOp == "key_up" ||
                rawOp == "mouse_move" || rawOp == "mouse_down" || rawOp == "mouse_up")
            {
                return true;
            }
            string refStr = GetStepOrReqRefId(copy);
            ArrayList pts = copy.ContainsKey("points") ? AsArrayList(copy["points"]) : null;
            bool hasPts = (pts != null && pts.Count >= 2);
            bool hasCoords = hasPts ||
                             HasSpatialAnchorOrCoordParam(copy);
            bool hasSel = refStr.Length > 0 ||
                          GetStringParam(copy, "automation_id", "").Trim().Length > 0 ||
                          GetStringParam(copy, "name", "").Trim().Length > 0 ||
                          GetStringParam(copy, "control_type", "").Trim().Length > 0 ||
                          GetStringParam(copy, "contains", "").Trim().Length > 0;
            string op = NormalizeActionName(rawOp.Length > 0 ? rawOp : "invoke", hasSel, hasCoords);
            string reqBtn = NormalizeMouseButtonName(GetStringParam(copy, "button", "left"));
            if (reqBtn != "left")
            {
                if (op == "click_at" || op == "win32_click_at")
                {
                    if (reqBtn == "right") op = "right_click_at";
                    else if (reqBtn == "middle") op = "middle_click_at";
                    else if (reqBtn == "double") op = "double_click_at";
                }
                else if (op == "invoke" || op == "win32_click")
                {
                    if (reqBtn == "right") op = "right_click";
                    else if (reqBtn == "middle") op = "middle_click";
                    else if (reqBtn == "double") op = "double_click";
                }
            }
            if (NonPhysicalBatchActions.Contains(op))
            {
                return false;
            }
            if (op == "physical_click" || op == "physical_type")
            {
                return GetBoolParam(copy, "confirm_foreground_intrusion", true);
            }
            bool batchAtomic = batchParams != null && GetBoolParam(batchParams, "atomic_physical", false);
            if (GetBoolParam(copy, "force_foreground_fallback", false) ||
                GetBoolParam(copy, "atomic_physical", false) ||
                batchAtomic ||
                HasModifiersParam(copy))
            {
                return true;
            }
            if (GetIntParam(copy, "hold_ms", 0) > 0 &&
                (op == "invoke" || op == "click_at" || op == "win32_click" || op == "win32_click_at" ||
                 op == "right_click" || op == "right_click_at" || op == "middle_click" || op == "middle_click_at" ||
                 op == "double_click" || op == "double_click_at"))
            {
                return true;
            }
            if (op == "drag_and_drop")
            {
                if (GetBoolParam(copy, "use_physical_drag", false) || reqBtn != "left" || hasPts)
                {
                    return true;
                }
            }
            if (op == "mouse_wheel" && GetBoolParam(copy, "force_foreground_fallback", false))
            {
                return true;
            }
            bool explicitAllowFgFalse = copy.ContainsKey("allow_foreground_fallback") && !GetBoolParam(copy, "allow_foreground_fallback", true);
            if (!explicitAllowFgFalse &&
                (op == "right_click" || op == "right_click_at" || op == "middle_click" || op == "middle_click_at" || op == "double_click" || op == "double_click_at"))
            {
                IntPtr stepHwnd = ResolveWindowHwnd(copy);
                if (stepHwnd == IntPtr.Zero && refStr.Length > 0) stepHwnd = ResolveHwndFromRefId(refStr);
                if (stepHwnd == IntPtr.Zero) stepHwnd = defaultBatchHwnd;
                if (IsShellTrayOrOverflowWindow(stepHwnd))
                {
                    return true;
                }
            }
            return false;
        }

        private static bool IsPhysicalBridgeBatchStep(Dictionary<string, object> step)
        {
            if (step == null) return false;
            string rawOp = GetStringParam(step, "action", GetStringParam(step, "op", GetStringParam(step, "type", ""))).Trim().ToLowerInvariant();
            return rawOp == "sleep_ms" ||
                   rawOp == "sleep" ||
                   rawOp == "wait" ||
                   rawOp == "wait_ms" ||
                   rawOp == "expect" ||
                   rawOp == "wait_el" ||
                   rawOp == "wait_for_window" ||
                   rawOp == "wait_window_closed" ||
                   rawOp == "read" ||
                   rawOp == "read_value" ||
                   rawOp == "find" ||
                   rawOp == "watch" ||
                   rawOp == "wait_change" ||
                   rawOp == "wait_for" ||
                   rawOp == "cu_watch";
        }

        private void CloseOuterPhysicalBatchScope(ref PhysicalInteractionSnapshot outerSnap, ref IDisposable outerLockScope, bool skipZOrderRestore = false)
        {
            ReleaseAllHeldPhysicalInputs();
            if (outerLockScope != null || outerSnap != null)
            {
                if (_physicalScopeDepth > 0)
                {
                    _physicalScopeDepth--;
                }
                _outerPhysicalSnapshot = null;
                try
                {
                    RestorePhysicalSnapshot(outerSnap, skipZOrderRestore);
                }
                finally
                {
                    outerSnap = null;
                    if (outerLockScope != null)
                    {
                        try { outerLockScope.Dispose(); } catch { }
                        outerLockScope = null;
                    }
                }
            }
        }

        private Dictionary<string, object> HandleBatch(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();
            NormalizeActionParams(p);
            if (GetBoolParam(p, "screenshot_after", false))
            {
                ClearLatestShot();
            }

            ArrayList rawSteps = GetBatchRawSteps(p);
            if (rawSteps == null)
            {
                sw.Stop();
                Dictionary<string, object> badBatch = new Dictionary<string, object>();
                badBatch["ok"] = false;
                badBatch["error_code"] = "INVALID_BATCH_PARAMS";
                badBatch["error"] = "cu_run requires a 'steps' (or 'actions') array.";
                badBatch["recovery_hint"] = "Fornisci un array 'steps' non vuoto per eseguire un batch.";
                badBatch["duration_ms"] = sw.ElapsedMilliseconds;
                badBatch["focus_stolen"] = false;
                return badBatch;
            }

            string topRefId = GetStepOrReqRefId(p);
            IntPtr defaultHwnd = ResolveWindowHwnd(p);
            if (defaultHwnd == IntPtr.Zero && !string.IsNullOrWhiteSpace(topRefId))
            {
                defaultHwnd = ResolveHwndFromRefId(topRefId);
            }
            if (defaultHwnd == IntPtr.Zero)
            {
                defaultHwnd = ResolveBatchFallbackHwnd(rawSteps);
            }

            IntPtr resolvedBatchHwnd = defaultHwnd;
            IntPtr activeBatchHwnd = defaultHwnd;
            Stack<IntPtr> hwndStack = new Stack<IntPtr>();
            uint defaultBatchPid = 0;
            if (resolvedBatchHwnd != IntPtr.Zero && NativeMethods.IsWindow(resolvedBatchHwnd) && p != null)
            {
                uint batchPid = 0;
                NativeMethods.GetWindowThreadProcessId(resolvedBatchHwnd, out batchPid);
                defaultBatchPid = batchPid;
                if (batchPid > 0)
                {
                    p["_fallback_pid"] = (int)batchPid;
                }
            }
            FocusTelemetryState before = CaptureTelemetryState(defaultHwnd);
            bool batchPreIconic = defaultHwnd != IntPtr.Zero && NativeMethods.IsWindow(defaultHwnd) && NativeMethods.IsIconic(defaultHwnd);
            bool autoUnminimized = EnsureWindowRestoredIfMinimized(defaultHwnd, "batch", p);
            if ((autoUnminimized || batchPreIconic) && p != null)
            {
                p["_target_was_iconic"] = true;
            }
            ActionPreState batchPreState = CaptureRichActionPreState(defaultHwnd, IntPtr.Zero, "batch", p);
            bool stopOnError = GetBoolParam(p, "stop_on_error", true);
            bool screenshotAfter = GetBoolParam(p, "screenshot_after", false);
            bool hasExplicitSnapshotAfter = p != null && p.ContainsKey("snapshot_after") && p["snapshot_after"] != null;
            bool snapshotAfter = hasExplicitSnapshotAfter
                ? GetBoolParam(p, "snapshot_after", true)
                : !screenshotAfter;
            bool atomicPhysical = GetBoolParam(p, "atomic_physical", false);
            bool batchKeepPopupOpen = GetBoolParam(p, "keep_popup_open", true);
            int panicAfterStep = GetIntParam(p, "panic_after_step", -1);

            bool[] stepIsPhysical = new bool[rawSteps.Count];
            bool[] stepIsBridge = new bool[rawSteps.Count];
            for (int si = 0; si < rawSteps.Count; si++)
            {
                Dictionary<string, object> stNorm = NormalizeBatchStep(rawSteps[si]);
                stepIsPhysical[si] = IsPhysicalBatchStep(stNorm, p, defaultHwnd);
                if (!stepIsPhysical[si])
                {
                    stepIsBridge[si] = IsPhysicalBridgeBatchStep(stNorm);
                }
            }
            int bridgeIdx = 0;
            while (bridgeIdx < rawSteps.Count)
            {
                if (!stepIsBridge[bridgeIdx])
                {
                    bridgeIdx++;
                    continue;
                }
                int runStart = bridgeIdx;
                while (bridgeIdx < rawSteps.Count && stepIsBridge[bridgeIdx])
                {
                    bridgeIdx++;
                }
                int runEnd = bridgeIdx - 1;
                bool hasPhysBefore = (runStart > 0 && stepIsPhysical[runStart - 1]);
                bool hasPhysAfter = (runEnd + 1 < rawSteps.Count && stepIsPhysical[runEnd + 1]);
                if (hasPhysBefore && hasPhysAfter)
                {
                    for (int k = runStart; k <= runEnd; k++)
                    {
                        stepIsPhysical[k] = true;
                    }
                }
            }

            int heldPrimitiveDepth = 0;
            bool batchNeedsActiveOp = GetBoolParam(p, "show_overlay", false) || GetBoolParam(p, "simulate_panic_stop", false);
            for (int hi = 0; hi < rawSteps.Count; hi++)
            {
                Dictionary<string, object> stHeld = NormalizeBatchStep(rawSteps[hi]);
                if (stHeld == null) continue;
                NormalizeActionParams(stHeld);
                string opHeld = GetStringParam(stHeld, "action", GetStringParam(stHeld, "op", GetStringParam(stHeld, "type", ""))).Trim().ToLowerInvariant();
                if (!batchNeedsActiveOp &&
                    opHeld != "launch_app" && opHeld != "launch" && opHeld != "start_app" &&
                    opHeld != "open" && opHeld != "start" &&
                    opHeld != "sleep_ms" && opHeld != "sleep" &&
                    opHeld != "wait" && opHeld != "wait_el" && opHeld != "expect" &&
                    opHeld != "read" && opHeld != "read_value")
                {
                    batchNeedsActiveOp = true;
                }
                bool isDown = (opHeld == "key_down" || opHeld == "mouse_down");
                bool isUp = (opHeld == "key_up" || opHeld == "mouse_up");
                if (isDown)
                {
                    heldPrimitiveDepth++;
                    stepIsPhysical[hi] = true;
                }
                else if (heldPrimitiveDepth > 0)
                {
                    stepIsPhysical[hi] = true;
                    if (isUp)
                    {
                        heldPrimitiveDepth--;
                    }
                }
            }

            if (batchNeedsActiveOp) BeginActiveOperation(p);
            PhysicalInteractionSnapshot outerPhysSnap = null;
            IDisposable outerLockScope = null;
            try
            {
                List<Dictionary<string, object>> stepResults = new List<Dictionary<string, object>>();
                List<Dictionary<string, object>> batchSpawnedWindows = new List<Dictionary<string, object>>();
                HashSet<long> batchSpawnedHwndSet = new HashSet<long>();
                bool allOk = true;
                int failedCount = 0;
                bool stoppedOnPopup = false;
                bool stoppedOnExpect = false;
                bool stoppedOnWaitTimeout = false;
                int failedStepIndex = -1;
                string firstErrorCode = null;
                string firstRecoveryHint = null;
                int stoppedStepsExecuted = 0;
                IntPtr stoppedBlockingModalHwnd = IntPtr.Zero;
                string lastRefId = null;
                string lastExecutedRefId = null;
                bool batchHadSaveIntent = false;
                bool lastStepWasCloseIntent = false;
                Dictionary<string, object> firstRealitySnapshot = null;

                try
                {
                    for (int i = 0; i < rawSteps.Count; i++)
                    {
                        if (IsPanicStopRequested())
                        {
                            sw.Stop();
                            Dictionary<string, object> abortRes = BuildAbortedResponse("cu_batch", resolvedBatchHwnd, before, sw.ElapsedMilliseconds);
                            abortRes["steps_executed"] = stepResults.Count;
                            abortRes["steps_total"] = rawSteps.Count;
                            abortRes["results"] = stepResults;
                            return abortRes;
                        }

                        if (_physicalScopeDepth == 0 && outerLockScope == null && stepIsPhysical[i])
                        {
                            Dictionary<string, object> peekStep = NormalizeBatchStep(rawSteps[i]);
                            IntPtr runHwnd = IntPtr.Zero;
                            if (peekStep != null)
                            {
                                runHwnd = ResolveWindowHwnd(peekStep);
                                if (runHwnd == IntPtr.Zero)
                                {
                                    string peekRef = GetStepOrReqRefId(peekStep);
                                    if (!string.IsNullOrEmpty(peekRef))
                                    {
                                        runHwnd = ResolveHwndFromRefId(peekRef);
                                    }
                                }
                            }
                            if (runHwnd == IntPtr.Zero)
                            {
                                runHwnd = activeBatchHwnd != IntPtr.Zero ? activeBatchHwnd : resolvedBatchHwnd;
                            }
                            outerPhysSnap = CapturePhysicalSnapshot(runHwnd, p);
                            if (!WaitForUserMicroIdle(400, 1800))
                            {
                                sw.Stop();
                                Dictionary<string, object> abortRes = BuildAbortedResponse("cu_batch", resolvedBatchHwnd, before, sw.ElapsedMilliseconds);
                                abortRes["steps_executed"] = stepResults.Count;
                                abortRes["steps_total"] = rawSteps.Count;
                                abortRes["results"] = stepResults;
                                return abortRes;
                            }
                            outerLockScope = InputLockGuard.EnterScope(4500);
                            _outerPhysicalSnapshot = outerPhysSnap;
                            _physicalScopeDepth++;
                        }
                        else if (outerLockScope != null && _physicalScopeDepth > 0)
                        {
                            HeartbeatPhysicalScope(4500);
                        }

                        Dictionary<string, object> step = NormalizeBatchStep(rawSteps[i]);
                        if (step == null) continue;
                        NormalizeActionParams(step);
                        if (p != null && p.ContainsKey("_target_was_iconic") && !step.ContainsKey("_target_was_iconic"))
                        {
                            step["_target_was_iconic"] = p["_target_was_iconic"];
                        }
                        if (p != null && p.ContainsKey("restore_cursor") && !step.ContainsKey("restore_cursor"))
                        {
                            step["restore_cursor"] = p["restore_cursor"];
                        }
                        if (!step.ContainsKey("keep_popup_open"))
                        {
                            step["keep_popup_open"] = batchKeepPopupOpen;
                            if (p == null || !p.ContainsKey("keep_popup_open") || p["keep_popup_open"] == null)
                            {
                                step["_keep_popup_inherited"] = true;
                            }
                        }
                        if (atomicPhysical && !step.ContainsKey("atomic_physical"))
                        {
                            step["atomic_physical"] = true;
                        }
                        string rawStepOp = GetStringParam(step, "action", GetStringParam(step, "op", GetStringParam(step, "type", ""))).Trim().ToLowerInvariant();
                    bool isExpectStep = (rawStepOp == "expect");
                    bool isWaitClosedStep = (rawStepOp == "wait_window_closed");
                    bool stepHasOwnWinSelector =
                        (step.ContainsKey("hwnd") && step["hwnd"] != null && step["hwnd"].ToString().Trim().Length > 0) ||
                        (step.ContainsKey("process") && step["process"] != null && step["process"].ToString().Trim().Length > 0) ||
                        (step.ContainsKey("target") && step["target"] != null && step["target"].ToString().Trim().Length > 0) ||
                        (step.ContainsKey("shell_target") && step["shell_target"] != null && step["shell_target"].ToString().Trim().Length > 0) ||
                        (!isExpectStep && step.ContainsKey("title_contains") && step["title_contains"] != null && step["title_contains"].ToString().Trim().Length > 0) ||
                        (!isExpectStep && step.ContainsKey("class_name") && step["class_name"] != null && step["class_name"].ToString().Trim().Length > 0);
                    if (p != null && !stepHasOwnWinSelector)
                    {
                        if (p.ContainsKey("target") && p["target"] != null) step["target"] = p["target"];
                        if (!isExpectStep && !isWaitClosedStep && p.ContainsKey("class_name") && p["class_name"] != null) step["class_name"] = p["class_name"];
                    }

                    string stepTargetRef = GetStepOrReqRefId(step);
                    ArrayList stepPts = step.ContainsKey("points") ? AsArrayList(step["points"]) : null;
                    bool hasPointsCoords = (stepPts != null && stepPts.Count >= 2);
                    bool hasPureCoordParams = HasSpatialAnchorOrCoordParam(step);
                    bool hasStepElementSelector =
                        GetStringParam(step, "automation_id", "").Trim().Length > 0 ||
                        GetStringParam(step, "name", "").Trim().Length > 0 ||
                        GetStringParam(step, "control_type", "").Trim().Length > 0 ||
                        GetStringParam(step, "contains", "").Trim().Length > 0 ||
                        GetStringParam(step, "target_role", "").Trim().Length > 0 ||
                        GetStringParam(step, "target_name_contains", "").Trim().Length > 0 ||
                        GetStringParam(step, "name_contains", "").Trim().Length > 0;
                    bool hasSelectorParams = stepTargetRef.Length > 0 || hasStepElementSelector;
                    string op = NormalizeActionName(rawStepOp.Length > 0 ? rawStepOp : "invoke", hasSelectorParams, hasPureCoordParams);

                    if ((rawStepOp.Length == 0 && !hasSelectorParams && !hasPureCoordParams && !hasPointsCoords) ||
                        !IsValidActionName(op, true))
                    {
                        Dictionary<string, object> badStep = new Dictionary<string, object>();
                        badStep["i"] = i;
                        badStep["op"] = rawStepOp.Length > 0 ? rawStepOp : "";
                        badStep["ok"] = false;
                        badStep["error_code"] = "INVALID_ACTION";
                        string errMsg = BuildInvalidActionErrorMessage(rawStepOp, true);
                        badStep["err"] = errMsg;
                        badStep["error"] = errMsg;
                        badStep["recovery_hint"] = "Usa un'azione valida di cu_run nello step (invoke, set_value, type, click, drag_and_drop, send_keys, launch_app, close_window, expect, wait_el, physical_click, ...).";
                        badStep["ms"] = 0L;
                        stepResults.Add(badStep);
                        failedCount++;
                        allOk = false;
                        if (failedStepIndex < 0) failedStepIndex = i;
                        if (string.IsNullOrEmpty(firstErrorCode)) firstErrorCode = "INVALID_ACTION";
                        if (string.IsNullOrEmpty(firstRecoveryHint)) firstRecoveryHint = badStep["recovery_hint"].ToString();
                        if (stopOnError)
                        {
                            break;
                        }
                        continue;
                    }

                    bool hasCoordParams = hasPureCoordParams || hasPointsCoords || op == "mouse_wheel" || op == "drag_and_drop" || op == "mouse_move" || op == "mouse_down" || op == "mouse_up";

                    if (!stepHasOwnWinSelector && activeBatchHwnd != IntPtr.Zero &&
                        op != "observe" && op != "cu_observe" && op != "sleep_ms" &&
                        op != "wait_for_window" && op != "wait_window_closed")
                    {
                        step["hwnd"] = FormatHwnd(activeBatchHwnd);
                    }
                    if (p != null && (!p.ContainsKey("_fallback_pid") || p["_fallback_pid"] == null))
                    {
                        IntPtr preStepHwnd = ResolveWindowHwnd(step);
                        if (preStepHwnd == IntPtr.Zero && stepTargetRef.Length > 0)
                        {
                            preStepHwnd = ResolveHwndFromRefId(stepTargetRef);
                        }
                        if (preStepHwnd != IntPtr.Zero && NativeMethods.IsWindow(preStepHwnd))
                        {
                            uint preStepPid = 0;
                            NativeMethods.GetWindowThreadProcessId(preStepHwnd, out preStepPid);
                            if (preStepPid > 0)
                            {
                                p["_fallback_pid"] = (int)preStepPid;
                            }
                        }
                    }
                    if (stepTargetRef.Length == 0 && lastRefId != null && op != "find" &&
                        op != "click_at" && op != "win32_click_at" && op != "double_click_at" && op != "right_click_at" && op != "middle_click_at" &&
                        op != "physical_click" && op != "physical_type" &&
                        op != "key_down" && op != "key_up" && op != "mouse_move" && op != "mouse_down" && op != "mouse_up" &&
                        op != "drag_and_drop" && op != "mouse_wheel" &&
                        op != "expect" && op != "wait_el" && op != "wait_for_window" && op != "wait_window_closed" && op != "launch_app" && op != "close_window" &&
                        op != "move_window" && op != "resize_window" && op != "window_state" &&
                        op != "screenshot" && op != "bg_screenshot" && op != "cu_screenshot" &&
                        op != "observe" && op != "cu_observe" && op != "sleep_ms" &&
                        !hasCoordParams && !hasStepElementSelector)
                    {
                        step["ref_id"] = lastRefId;
                        stepTargetRef = lastRefId;
                    }

                    Stopwatch stepSw = Stopwatch.StartNew();
                    Dictionary<string, object> stepOut;
                    try
                    {
                        if (op == "sleep_ms")
                        {
                            int ms = GetIntParam(
                                step,
                                "sleep_ms",
                                GetIntParam(step, "ms", GetIntParam(step, "wait_ms", GetIntParam(step, "duration_ms", GetIntParam(step, "value", 100)))));
                            int slept = 0;
                            int sinceBeat = 0;
                            while (slept < ms && ms <= 30000)
                            {
                                if (IsPanicStopRequested()) break;
                                int chunk = Math.Min(25, ms - slept);
                                Thread.Sleep(chunk);
                                slept += chunk;
                                sinceBeat += chunk;
                                if (_physicalScopeDepth > 0 && sinceBeat >= 1000)
                                {
                                    HeartbeatPhysicalScope(4500);
                                    sinceBeat = 0;
                                }
                            }
                            stepOut = new Dictionary<string, object>();
                            stepOut["ok"] = !IsPanicStopRequested();
                            stepOut["op"] = "sleep_ms";
                            stepOut["slept_ms"] = slept;
                        }
                        else if (op == "observe" || op == "cu_observe")
                        {
                            stepOut = HandleObserveWithOptionalStatus(step);
                        }
                        else if (op == "find")
                        {
                            stepOut = HandleFind(step);
                            if (stepOut.ContainsKey("matches") && stepOut["matches"] is List<string>)
                            {
                                List<string> m = (List<string>)stepOut["matches"];
                                if (m.Count > 0 && !string.IsNullOrEmpty(m[0]))
                                {
                                    int pIdx = m[0].IndexOf('|');
                                    lastRefId = pIdx > 0 ? m[0].Substring(0, pIdx) : m[0];
                                }
                                else
                                {
                                    stepOut["ok"] = false;
                                    stepOut["error_code"] = "ELEMENT_NOT_FOUND";
                                    stepOut["error"] = "No matching element found in batch find step.";
                                    stepOut["recovery_hint"] = "Nessun elemento trovato nello step find: verifica con cu_inspect(mode:'snapshot', diff:false).";
                                }
                            }
                        }
                        else if (op == "grid_get")
                        {
                            stepOut = HandleGridGet(step);
                        }
                        else if (op == "screenshot" || op == "bg_screenshot" || op == "cu_screenshot")
                        {
                            stepOut = HandleScreenshot(step);
                        }
                        else if (op == "wait_for_window")
                        {
                            string wantCls = GetStringParam(step, "class_name", "").Trim();
                            string wantTitle = GetStringParam(step, "title_contains", "").Trim();
                            bool samePid = GetBoolParam(step, "same_pid", defaultHwnd != IntPtr.Zero);
                            int timeoutMs = Math.Max(100, Math.Min(30000, GetIntParam(step, "timeout_ms", 3000)));
                            uint expectedPid = defaultBatchPid;
                            if (expectedPid == 0 && defaultHwnd != IntPtr.Zero && NativeMethods.IsWindow(defaultHwnd))
                            {
                                NativeMethods.GetWindowThreadProcessId(defaultHwnd, out expectedPid);
                            }

                            IntPtr foundHwnd = IntPtr.Zero;
                            string foundTitle = "";
                            string foundCls = "";
                            Stopwatch wSw = Stopwatch.StartNew();
                            int sinceBeat = 0;

                            while (wSw.ElapsedMilliseconds <= timeoutMs)
                            {
                                if (IsPanicStopRequested()) break;
                                EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                                {
                                    if (hWnd == IntPtr.Zero || hWnd == defaultHwnd || hWnd == activeBatchHwnd) return true;
                                    if (!NativeMethods.IsWindowVisible(hWnd)) return true;

                                    if (samePid && expectedPid > 0)
                                    {
                                        uint wPid = 0;
                                        NativeMethods.GetWindowThreadProcessId(hWnd, out wPid);
                                        if (wPid != expectedPid) return true;
                                    }

                                    string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                                    if (wantCls.Length > 0 && !string.Equals(cls, wantCls, StringComparison.OrdinalIgnoreCase))
                                    {
                                        return true;
                                    }

                                    string ttl = NativeMethods.GetWindowTitle(hWnd) ?? "";
                                    if (wantTitle.Length > 0 && ttl.IndexOf(wantTitle, StringComparison.OrdinalIgnoreCase) < 0)
                                    {
                                        return true;
                                    }

                                    foundHwnd = hWnd;
                                    foundTitle = ttl;
                                    foundCls = cls;
                                    return false;
                                });

                                if (foundHwnd != IntPtr.Zero) break;
                                Thread.Sleep(40);
                                sinceBeat += 40;
                                if (_physicalScopeDepth > 0 && sinceBeat >= 1000)
                                {
                                    HeartbeatPhysicalScope(4500);
                                    sinceBeat = 0;
                                }
                            }

                            stepOut = new Dictionary<string, object>();
                            stepOut["op"] = "wait_for_window";
                            if (foundHwnd != IntPtr.Zero)
                            {
                                if (activeBatchHwnd != IntPtr.Zero && activeBatchHwnd != foundHwnd)
                                {
                                    hwndStack.Push(activeBatchHwnd);
                                }
                                activeBatchHwnd = foundHwnd;
                                Thread.Sleep(80);
                                stepOut["ok"] = true;
                                stepOut["found_hwnd"] = FormatHwnd(foundHwnd);
                                stepOut["hwnd"] = FormatHwnd(foundHwnd);
                                stepOut["title"] = foundTitle;
                                stepOut["class_name"] = foundCls;
                            }
                            else
                            {
                                stepOut["ok"] = false;
                                stepOut["error_code"] = "WAIT_WINDOW_TIMEOUT";
                                stepOut["error"] = "wait_for_window timed out after " + timeoutMs + "ms (class_name='" + wantCls + "', title_contains='" + wantTitle + "', same_pid=" + samePid + ").";
                                stepOut["recovery_hint"] = "Finestra attesa non trovata/chiusa nel timeout: verifica finestre aperte con cu_observe.";
                                IntPtr waitSnapHwnd = activeBatchHwnd != IntPtr.Zero ? activeBatchHwnd : resolvedBatchHwnd;
                                stepOut["reality_snapshot"] = BuildCompactRealitySnapshot(waitSnapHwnd, wantTitle, "", wantCls, false, true);
                            }
                        }
                        else if (op == "wait_window_closed")
                        {
                            int timeoutMs = Math.Max(100, Math.Min(30000, GetIntParam(step, "timeout_ms", 3000)));
                            bool restoreParent = GetBoolParam(step, "restore_parent_hwnd", true);
                            string wantCls = GetStringParam(step, "class_name", "").Trim();
                            string wantTitle = GetStringParam(step, "title_contains", "").Trim();
                            IntPtr explicitStepHwnd = (step != null && step.ContainsKey("hwnd") && step["hwnd"] != null)
                                ? ParseHwndValue(step["hwnd"])
                                : IntPtr.Zero;
                            bool matchBySelector = (wantCls.Length > 0 || wantTitle.Length > 0);
                            IntPtr watchHwnd = IntPtr.Zero;
                            bool closed = false;
                            Stopwatch wSw = Stopwatch.StartNew();
                            int sinceBeat = 0;

                            if (matchBySelector)
                            {
                                uint expectedPid = defaultBatchPid;
                                if (expectedPid == 0 && defaultHwnd != IntPtr.Zero && NativeMethods.IsWindow(defaultHwnd))
                                {
                                    NativeMethods.GetWindowThreadProcessId(defaultHwnd, out expectedPid);
                                }
                                if (expectedPid == 0 && resolvedBatchHwnd != IntPtr.Zero && NativeMethods.IsWindow(resolvedBatchHwnd))
                                {
                                    NativeMethods.GetWindowThreadProcessId(resolvedBatchHwnd, out expectedPid);
                                }
                                bool samePid = GetBoolParam(step, "same_pid", expectedPid > 0);

                                while (wSw.ElapsedMilliseconds <= timeoutMs)
                                {
                                    if (IsPanicStopRequested()) break;
                                    IntPtr matchedHwnd = IntPtr.Zero;
                                    EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                                    {
                                        if (hWnd == IntPtr.Zero) return true;
                                        if (!NativeMethods.IsWindowVisible(hWnd)) return true;

                                        if (samePid && expectedPid > 0)
                                        {
                                            uint wPid = 0;
                                            NativeMethods.GetWindowThreadProcessId(hWnd, out wPid);
                                            if (wPid != expectedPid) return true;
                                        }

                                        string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                                        if (wantCls.Length > 0 && !string.Equals(cls, wantCls, StringComparison.OrdinalIgnoreCase))
                                        {
                                            return true;
                                        }

                                        string ttl = NativeMethods.GetWindowTitle(hWnd) ?? "";
                                        if (wantTitle.Length > 0 && ttl.IndexOf(wantTitle, StringComparison.OrdinalIgnoreCase) < 0)
                                        {
                                            return true;
                                        }

                                        matchedHwnd = hWnd;
                                        return false;
                                    });

                                    if (matchedHwnd != IntPtr.Zero)
                                    {
                                        watchHwnd = matchedHwnd;
                                    }
                                    else
                                    {
                                        closed = true;
                                        break;
                                    }

                                    Thread.Sleep(40);
                                    sinceBeat += 40;
                                    if (_physicalScopeDepth > 0 && sinceBeat >= 1000)
                                    {
                                        HeartbeatPhysicalScope(4500);
                                        sinceBeat = 0;
                                    }
                                }

                                if (watchHwnd == IntPtr.Zero)
                                {
                                    watchHwnd = (explicitStepHwnd != IntPtr.Zero) ? explicitStepHwnd : activeBatchHwnd;
                                }
                            }
                            else
                            {
                                watchHwnd = (explicitStepHwnd != IntPtr.Zero) ? explicitStepHwnd : activeBatchHwnd;
                                while (wSw.ElapsedMilliseconds <= timeoutMs)
                                {
                                    if (IsPanicStopRequested()) break;
                                    if (watchHwnd == IntPtr.Zero || !NativeMethods.IsWindow(watchHwnd) || !NativeMethods.IsWindowVisible(watchHwnd))
                                    {
                                        closed = true;
                                        break;
                                    }
                                    Thread.Sleep(40);
                                    sinceBeat += 40;
                                    if (_physicalScopeDepth > 0 && sinceBeat >= 1000)
                                    {
                                        HeartbeatPhysicalScope(4500);
                                        sinceBeat = 0;
                                    }
                                }
                            }

                            stepOut = new Dictionary<string, object>();
                            stepOut["op"] = "wait_window_closed";
                            if (closed)
                            {
                                Thread.Sleep(150);
                                IntPtr restoredHwnd = IntPtr.Zero;
                                if (restoreParent)
                                {
                                    while (hwndStack.Count > 0)
                                    {
                                        IntPtr cand = hwndStack.Pop();
                                        if (cand != IntPtr.Zero && cand != watchHwnd && NativeMethods.IsWindow(cand))
                                        {
                                            restoredHwnd = cand;
                                            break;
                                        }
                                    }
                                    if (restoredHwnd == IntPtr.Zero && defaultHwnd != IntPtr.Zero && defaultHwnd != watchHwnd && NativeMethods.IsWindow(defaultHwnd))
                                    {
                                        restoredHwnd = defaultHwnd;
                                    }
                                    if (restoredHwnd == IntPtr.Zero && resolvedBatchHwnd != IntPtr.Zero && resolvedBatchHwnd != watchHwnd && NativeMethods.IsWindow(resolvedBatchHwnd))
                                    {
                                        restoredHwnd = resolvedBatchHwnd;
                                    }
                                    if (restoredHwnd != IntPtr.Zero)
                                    {
                                        activeBatchHwnd = restoredHwnd;
                                    }
                                }
                                stepOut["ok"] = true;
                                stepOut["closed"] = true;
                                stepOut["active_hwnd"] = FormatHwnd(activeBatchHwnd);
                                if (restoredHwnd != IntPtr.Zero)
                                {
                                    stepOut["restored_hwnd"] = FormatHwnd(restoredHwnd);
                                }
                            }
                            else
                            {
                                stepOut["ok"] = false;
                                stepOut["closed"] = false;
                                stepOut["error_code"] = "WAIT_WINDOW_TIMEOUT";
                                stepOut["error"] = matchBySelector
                                    ? ("wait_window_closed timed out after " + timeoutMs + "ms (class_name='" + wantCls + "', title_contains='" + wantTitle + "', hwnd=" + FormatHwnd(watchHwnd) + ").")
                                    : ("wait_window_closed timed out after " + timeoutMs + "ms for hwnd " + FormatHwnd(watchHwnd) + ".");
                                stepOut["recovery_hint"] = "Finestra attesa non trovata/chiusa nel timeout: verifica finestre aperte con cu_observe.";
                                stepOut["reality_snapshot"] = BuildCompactRealitySnapshot(watchHwnd, wantTitle, "", wantCls, false, true);
                            }
                        }
                        else if (op == "watch" || op == "wait_change" || op == "wait_for" || op == "cu_watch")
                        {
                            stepOut = HandleWatch(step);
                        }
                        else
                        {
                            bool isCoordOrKeyOp =
                                hasCoordParams ||
                                op == "click_at" || op == "win32_click_at" || op == "double_click_at" || op == "right_click_at" || op == "middle_click_at" ||
                                op == "double_click" || op == "right_click" || op == "middle_click" ||
                                op == "physical_click" || op == "physical_type" ||
                                op == "key_down" || op == "key_up" || op == "mouse_move" || op == "mouse_down" || op == "mouse_up" ||
                                op == "drag_and_drop" || op == "mouse_wheel" ||
                                op == "expect" || op == "wait_el" || op == "launch_app" || op == "close_window" ||
                                op == "move_window" || op == "resize_window" || op == "window_state" ||
                                op == "send_keys_post" || op == "type_text";
                            if (stepTargetRef.Length == 0 && !isCoordOrKeyOp && !hasStepElementSelector)
                            {
                                stepOut = new Dictionary<string, object>();
                                stepOut["ok"] = false;
                                stepOut["op"] = op;
                                stepOut["error_code"] = "MISSING_TARGET";
                                stepOut["error"] = "Step missing target ref_id (or ref / coordinates).";
                                stepOut["recovery_hint"] = "Specifica ref_id, selettore (target_role/target_name_contains) oppure coordinate x,y.";
                            }
                            else
                            {
                                step["action"] = op;
                                stepOut = HandleAction(step, true);
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        stepOut = new Dictionary<string, object>();
                        stepOut["ok"] = false;
                        stepOut["op"] = op;
                        stepOut["error_code"] = "STEP_EXECUTION_ERROR";
                        stepOut["error"] = ex.Message;
                        stepOut["recovery_hint"] = "Errore durante l'esecuzione dello step: verifica lo stato finestra con cu_inspect(mode:'snapshot', diff:false).";
                    }
                    stepSw.Stop();

                    if (stepOut.ContainsKey("auto_unminimized") && stepOut["auto_unminimized"] is bool && (bool)stepOut["auto_unminimized"])
                    {
                        autoUnminimized = true;
                    }
                    bool stepOptional = GetBoolParam(step, "optional", false);
                    bool stepOk = stepOut.ContainsKey("ok") && stepOut["ok"] is bool && (bool)stepOut["ok"];

                    Dictionary<string, object> compactStep = new Dictionary<string, object>();
                    compactStep["i"] = i;
                    compactStep["op"] = op;
                    string stepRef = GetStringParam(stepOut, "ref_id", stepTargetRef).Trim();
                    if (op == "find" && stepRef.Length == 0 && lastRefId != null && stepOk)
                    {
                        stepRef = lastRefId;
                    }
                    if (stepRef.Length > 0)
                    {
                        compactStep["ref"] = stepRef;
                        lastExecutedRefId = stepRef;
                    }
                    compactStep["ok"] = stepOk;

                    string stepVal = null;
                    if (stepOut.ContainsKey("value") && stepOut["value"] != null && stepOut["value"].ToString().Length > 0)
                    {
                        stepVal = stepOut["value"].ToString();
                    }
                    else if (stepOut.ContainsKey("win32_text") && stepOut["win32_text"] != null && stepOut["win32_text"].ToString().Length > 0)
                    {
                        stepVal = stepOut["win32_text"].ToString();
                    }
                    else if ((op == "read" || op == "read_value") && stepOut.ContainsKey("name") && stepOut["name"] != null && stepOut["name"].ToString().Length > 0)
                    {
                        stepVal = stepOut["name"].ToString();
                    }
                    if (!string.IsNullOrEmpty(stepVal))
                    {
                        compactStep["val"] = stepVal;
                    }
                    if (op == "wait_for_window")
                    {
                        if (stepOut.ContainsKey("found_hwnd")) compactStep["found_hwnd"] = stepOut["found_hwnd"];
                        if (stepOut.ContainsKey("title")) compactStep["title"] = stepOut["title"];
                        if (stepOut.ContainsKey("class_name")) compactStep["class_name"] = stepOut["class_name"];
                    }
                    else if (op == "wait_window_closed")
                    {
                        if (stepOut.ContainsKey("closed")) compactStep["closed"] = stepOut["closed"];
                        if (stepOut.ContainsKey("active_hwnd")) compactStep["active_hwnd"] = stepOut["active_hwnd"];
                        if (stepOut.ContainsKey("restored_hwnd")) compactStep["restored_hwnd"] = stepOut["restored_hwnd"];
                    }

                    if (stepOut.ContainsKey("error_code") && stepOut["error_code"] != null && stepOut["error_code"].ToString().Length > 0)
                    {
                        compactStep["error_code"] = stepOut["error_code"].ToString();
                    }
                    if (stepOut.ContainsKey("error") && stepOut["error"] != null && stepOut["error"].ToString().Length > 0)
                    {
                        string errStr = stepOut["error"].ToString();
                        compactStep["err"] = errStr;
                        compactStep["error"] = errStr;
                    }
                    if (!stepOk && stepOut.ContainsKey("recovery_hint") && stepOut["recovery_hint"] != null && stepOut["recovery_hint"].ToString().Length > 0)
                    {
                        compactStep["recovery_hint"] = stepOut["recovery_hint"].ToString();
                    }
                    if (op == "expect")
                    {
                        if (stepOut.ContainsKey("matched")) compactStep["matched"] = stepOut["matched"];
                        if (stepOut.ContainsKey("expected")) compactStep["expected"] = stepOut["expected"];
                        if (stepOut.ContainsKey("actual")) compactStep["actual"] = stepOut["actual"];
                        if (stepOut.ContainsKey("matched_name")) compactStep["matched_name"] = stepOut["matched_name"];
                        if (stepOut.ContainsKey("matched_role")) compactStep["matched_role"] = stepOut["matched_role"];
                    }
                    else if (op == "wait_el")
                    {
                        if (stepOut.ContainsKey("elapsed_ms")) compactStep["elapsed_ms"] = stepOut["elapsed_ms"];
                        if (stepOut.ContainsKey("state")) compactStep["state"] = stepOut["state"];
                        if (stepOut.ContainsKey("matched_name")) compactStep["matched_name"] = stepOut["matched_name"];
                        if (stepOut.ContainsKey("matched_role")) compactStep["matched_role"] = stepOut["matched_role"];
                    }
                    if (stepOut.ContainsKey("safe_draft_blocked") && stepOut["safe_draft_blocked"] is bool && (bool)stepOut["safe_draft_blocked"])
                    {
                        compactStep["safe_draft_blocked"] = true;
                    }
                    if (stepOut.ContainsKey("reason") && stepOut["reason"] != null)
                    {
                        compactStep["reason"] = stepOut["reason"].ToString();
                        before.Reason = stepOut["reason"].ToString();
                    }

                    long stepMs = stepOut.ContainsKey("duration_ms") && stepOut["duration_ms"] != null
                        ? Convert.ToInt64(stepOut["duration_ms"], CultureInfo.InvariantCulture)
                        : stepSw.ElapsedMilliseconds;
                    compactStep["ms"] = stepMs;

                    if (stepOut.ContainsKey("focus_stolen") && stepOut["focus_stolen"] is bool && (bool)stepOut["focus_stolen"])
                    {
                        compactStep["focus_stolen"] = true;
                        before.FocusStolenForced = true;
                    }
                    if (stepOptional)
                    {
                        compactStep["optional"] = true;
                    }
                    List<Dictionary<string, object>> stepSpawned = null;
                    if (stepOut.ContainsKey("spawned_windows") && stepOut["spawned_windows"] is List<Dictionary<string, object>>)
                    {
                        stepSpawned = (List<Dictionary<string, object>>)stepOut["spawned_windows"];
                        if (stepSpawned.Count > 0)
                        {
                            compactStep["spawned_windows"] = stepSpawned;
                            for (int si = 0; si < stepSpawned.Count; si++)
                            {
                                IntPtr sh = ExtractWindowHwndFromDict(stepSpawned[si]);
                                if (sh != IntPtr.Zero && batchSpawnedHwndSet.Add(sh.ToInt64()))
                                {
                                    batchSpawnedWindows.Add(stepSpawned[si]);
                                }
                            }
                        }
                    }
                    if (stepOut.ContainsKey("popup_snapshot") && stepOut["popup_snapshot"] != null)
                    {
                        compactStep["popup_snapshot"] = stepOut["popup_snapshot"];
                    }
                    if (stepOut.ContainsKey("window_content_state") && stepOut["window_content_state"] != null)
                    {
                        compactStep["window_content_state"] = stepOut["window_content_state"];
                    }
                    if (stepOut.ContainsKey("auto_resolved_ref") && stepOut["auto_resolved_ref"] != null)
                    {
                        compactStep["auto_resolved_ref"] = stepOut["auto_resolved_ref"];
                    }
                    if (stepOut.ContainsKey("auto_retargeted_dialog_hwnd") && stepOut["auto_retargeted_dialog_hwnd"] != null)
                    {
                        compactStep["auto_retargeted_dialog_hwnd"] = stepOut["auto_retargeted_dialog_hwnd"];
                    }
                    if (stepOut.ContainsKey("title_changed") && stepOut["title_changed"] != null)
                    {
                        compactStep["title_changed"] = stepOut["title_changed"];
                    }
                    if (stepOut.ContainsKey("blocking_dialog") && stepOut["blocking_dialog"] != null)
                    {
                        compactStep["blocking_dialog"] = stepOut["blocking_dialog"];
                    }
                    if (stepOut.ContainsKey("no_visible_change") && stepOut["no_visible_change"] is bool && (bool)stepOut["no_visible_change"])
                    {
                        compactStep["no_visible_change"] = true;
                    }
                    if (stepOut.ContainsKey("coaching_hint") && stepOut["coaching_hint"] != null && stepOut["coaching_hint"].ToString().Length > 0)
                    {
                        compactStep["coaching_hint"] = stepOut["coaching_hint"].ToString();
                    }
                    if (stepOut.ContainsKey("pending_dialog_action") && stepOut["pending_dialog_action"] is bool && (bool)stepOut["pending_dialog_action"])
                    {
                        compactStep["pending_dialog_action"] = true;
                    }
                    if (stepOut.ContainsKey("still_unsaved") && stepOut["still_unsaved"] is bool && (bool)stepOut["still_unsaved"])
                    {
                        compactStep["still_unsaved"] = true;
                    }
                    if (stepOut.ContainsKey("window_still_open") && stepOut["window_still_open"] is bool && (bool)stepOut["window_still_open"])
                    {
                        compactStep["window_still_open"] = true;
                    }
                    if (stepOut.ContainsKey("next_step_hint") && stepOut["next_step_hint"] != null && stepOut["next_step_hint"].ToString().Length > 0)
                    {
                        compactStep["next_step_hint"] = stepOut["next_step_hint"].ToString();
                    }
                    if (stepOut.ContainsKey("reality_snapshot") && stepOut["reality_snapshot"] is Dictionary<string, object>)
                    {
                        Dictionary<string, object> rs = (Dictionary<string, object>)stepOut["reality_snapshot"];
                        compactStep["reality_snapshot"] = rs;
                        if (!stepOk && firstRealitySnapshot == null)
                        {
                            firstRealitySnapshot = rs;
                        }
                    }
                    if (IsSaveIntentAction(op, step))
                    {
                        batchHadSaveIntent = true;
                    }
                    string stepMatchedNm = stepOut.ContainsKey("matched_name") && stepOut["matched_name"] != null ? stepOut["matched_name"].ToString() : "";
                    lastStepWasCloseIntent = IsCloseIntentAction(op, step, stepMatchedNm, stepRef);
                    if (stepOut.ContainsKey("monitor_index") && stepOut["monitor_index"] != null)
                    {
                        compactStep["monitor_index"] = stepOut["monitor_index"];
                    }
                    if (stepOut.ContainsKey("rect_after") && stepOut["rect_after"] != null)
                    {
                        compactStep["rect_after"] = stepOut["rect_after"];
                    }
                    if (op == "find" && stepOut.ContainsKey("matches") && stepOut["matches"] is List<string>)
                    {
                        List<string> fMatches = (List<string>)stepOut["matches"];
                        if (fMatches.Count > 0) compactStep["matches"] = fMatches;
                    }
                    else if (op == "grid_get" && stepOut.ContainsKey("rows"))
                    {
                        compactStep["rows"] = stepOut["rows"];
                    }
                    else if ((op == "screenshot" || op == "bg_screenshot" || op == "cu_screenshot") && stepOut.ContainsKey("file_path"))
                    {
                        compactStep["file_path"] = stepOut["file_path"];
                    }
                    else if (op == "wait_for_window")
                    {
                        if (stepOut.ContainsKey("found_hwnd")) compactStep["found_hwnd"] = stepOut["found_hwnd"];
                        if (stepOut.ContainsKey("title")) compactStep["title"] = stepOut["title"];
                        if (stepOut.ContainsKey("class_name")) compactStep["class_name"] = stepOut["class_name"];
                    }
                    else if (op == "wait_window_closed")
                    {
                        if (stepOut.ContainsKey("closed")) compactStep["closed"] = stepOut["closed"];
                        if (stepOut.ContainsKey("active_hwnd")) compactStep["active_hwnd"] = stepOut["active_hwnd"];
                        if (stepOut.ContainsKey("restored_hwnd")) compactStep["restored_hwnd"] = stepOut["restored_hwnd"];
                    }
                    else if (op == "watch" || op == "wait_change" || op == "wait_for" || op == "cu_watch")
                    {
                        if (stepOut.ContainsKey("matched")) compactStep["matched"] = stepOut["matched"];
                        if (stepOut.ContainsKey("timed_out")) compactStep["timed_out"] = stepOut["timed_out"];
                        if (stepOut.ContainsKey("value_before")) compactStep["value_before"] = stepOut["value_before"];
                        if (stepOut.ContainsKey("value_after"))
                        {
                            compactStep["value_after"] = stepOut["value_after"];
                            if (!compactStep.ContainsKey("val") && stepOut["value_after"] != null)
                            {
                                compactStep["val"] = stepOut["value_after"].ToString();
                            }
                        }
                        if (stepOut.ContainsKey("value_numeric")) compactStep["value_numeric"] = stepOut["value_numeric"];
                        if (stepOut.ContainsKey("polls")) compactStep["polls"] = stepOut["polls"];
                        if (stepOut.ContainsKey("elapsed_ms")) compactStep["elapsed_ms"] = stepOut["elapsed_ms"];
                        if (stepOut.ContainsKey("events")) compactStep["events"] = stepOut["events"];
                    }

                    stepResults.Add(compactStep);

                    if (panicAfterStep >= 0 && i == panicAfterStep)
                    {
                        TriggerPanicStop("STEP_LIMIT_PANIC_TEST");
                    }

                    if (resolvedBatchHwnd == IntPtr.Zero)
                    {
                        IntPtr stepOutHwnd = stepOut.ContainsKey("hwnd") ? ParseHwndValue(stepOut["hwnd"]) : IntPtr.Zero;
                        if (stepOutHwnd != IntPtr.Zero)
                        {
                            resolvedBatchHwnd = stepOutHwnd;
                        }
                        else
                        {
                            IntPtr stepParamHwnd = ResolveWindowHwnd(step);
                            if (stepParamHwnd != IntPtr.Zero)
                            {
                                resolvedBatchHwnd = stepParamHwnd;
                            }
                            else if (stepRef.Length > 0)
                            {
                                resolvedBatchHwnd = ResolveHwndFromRefId(stepRef);
                            }
                        }
                        if (activeBatchHwnd == IntPtr.Zero && resolvedBatchHwnd != IntPtr.Zero)
                        {
                            activeBatchHwnd = resolvedBatchHwnd;
                        }
                        if (defaultBatchPid == 0 && resolvedBatchHwnd != IntPtr.Zero && NativeMethods.IsWindow(resolvedBatchHwnd))
                        {
                            uint latePid = 0;
                            NativeMethods.GetWindowThreadProcessId(resolvedBatchHwnd, out latePid);
                            if (latePid > 0)
                            {
                                defaultBatchPid = latePid;
                                if (p != null && (!p.ContainsKey("_fallback_pid") || p["_fallback_pid"] == null))
                                {
                                    p["_fallback_pid"] = (int)latePid;
                                }
                            }
                        }
                    }

                    if (!stepOk && !stepOptional)
                    {
                        failedCount++;
                        allOk = false;
                        if (failedStepIndex < 0) failedStepIndex = i;
                        string stepErrCode = GetStringParam(stepOut, "error_code", "");
                        string stepRecHint = GetStringParam(stepOut, "recovery_hint", "");
                        if (string.IsNullOrEmpty(firstErrorCode) && stepErrCode.Length > 0) firstErrorCode = stepErrCode;
                        if (string.IsNullOrEmpty(firstRecoveryHint) && stepRecHint.Length > 0) firstRecoveryHint = stepRecHint;

                        if (op == "expect")
                        {
                            stoppedOnExpect = true;
                            failedStepIndex = i;
                            if (!atomicPhysical && outerLockScope != null)
                            {
                                CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope);
                            }
                            break;
                        }
                        if (op == "wait_el" && string.Equals(stepErrCode, "WAIT_EL_TIMEOUT", StringComparison.Ordinal))
                        {
                            stoppedOnWaitTimeout = true;
                            failedStepIndex = i;
                            if (!atomicPhysical && outerLockScope != null)
                            {
                                CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope);
                            }
                            break;
                        }
                        if (stopOnError)
                        {
                            if (string.Equals(stepErrCode, "WAIT_WINDOW_TIMEOUT", StringComparison.Ordinal))
                            {
                                stoppedOnWaitTimeout = true;
                            }
                            if (!atomicPhysical && outerLockScope != null)
                            {
                                CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope);
                            }
                            break;
                        }
                    }

                    bool nextHandlesPopup = false;
                    if (i + 1 < rawSteps.Count)
                    {
                        Dictionary<string, object> nextSt = NormalizeBatchStep(rawSteps[i + 1]);
                        if (nextSt != null)
                        {
                            string nextOp = GetStringParam(nextSt, "action", GetStringParam(nextSt, "op", GetStringParam(nextSt, "type", ""))).Trim().ToLowerInvariant();
                            if (nextOp == "wait_for_window" || nextOp == "wait_window_closed" ||
                                nextOp == "sleep_ms" || nextOp == "sleep" || nextOp == "wait" || nextOp == "wait_ms")
                            {
                                nextHandlesPopup = true;
                            }
                        }
                    }

                    IntPtr popupCheckTargetHwnd = activeBatchHwnd != IntPtr.Zero ? activeBatchHwnd : resolvedBatchHwnd;
                    bool hitRealPopup = HasBatchBlockingPopupWindow(stepSpawned, popupCheckTargetHwnd, atomicPhysical);
                    if (!hitRealPopup &&
                        i < rawSteps.Count - 1 &&
                        !nextHandlesPopup &&
                        stepOk &&
                        (op == "invoke" || op == "click" || op == "set_value"))
                    {
                        IntPtr modalCheckHwnd = activeBatchHwnd != IntPtr.Zero ? activeBatchHwnd : resolvedBatchHwnd;
                        if (modalCheckHwnd != IntPtr.Zero)
                        {
                            IntPtr detectedModal = FindBlockingModalDialog(modalCheckHwnd);
                            if (detectedModal != IntPtr.Zero)
                            {
                                hitRealPopup = true;
                                stoppedBlockingModalHwnd = detectedModal;
                            }
                        }
                    }

                    if (i < rawSteps.Count - 1 && hitRealPopup && !nextHandlesPopup)
                    {
                        stoppedOnPopup = true;
                        stoppedStepsExecuted = i + 1;
                        if (!atomicPhysical && outerLockScope != null)
                        {
                            CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope, batchKeepPopupOpen);
                        }
                        break;
                    }

                    if (outerLockScope != null)
                    {
                        if (!atomicPhysical)
                        {
                            if (i + 1 >= rawSteps.Count || !stepIsPhysical[i + 1])
                            {
                                CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope, false);
                            }
                        }
                        else if (!HasAnyHeldPhysicalInput())
                        {
                            bool hasRemainingPhysical = false;
                            for (int r = i + 1; r < rawSteps.Count; r++)
                            {
                                if (stepIsPhysical[r])
                                {
                                    hasRemainingPhysical = true;
                                    break;
                                }
                            }
                            if (!hasRemainingPhysical)
                            {
                                CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope, false);
                            }
                        }
                    }

                    if (i + 1 < rawSteps.Count && !IsPanicStopRequested())
                    {
                        bool hasExplicitDelay = step.ContainsKey("delay_ms") && step["delay_ms"] != null;
                        if (hasExplicitDelay)
                        {
                            int explicitDelayMs = Math.Max(0, Math.Min(5000, GetIntParam(step, "delay_ms", 0)));
                            if (explicitDelayMs > 0)
                            {
                                Thread.Sleep(explicitDelayMs);
                            }
                        }
                        else if (stepIsPhysical[i + 1] && op != "sleep_ms")
                        {
                            bool stepUsedPhysicalFallback = stepOut.ContainsKey("focus_stolen") && stepOut["focus_stolen"] is bool && (bool)stepOut["focus_stolen"];
                            bool isSettleablePhysicalOp =
                                op == "physical_click" || op == "physical_type" ||
                                op == "mouse_up" || op == "key_up" ||
                                (stepUsedPhysicalFallback && op != "drag_and_drop" && op != "mouse_move" && op != "mouse_down" && op != "key_down");
                            bool isUiaBeforeRealPhysical = false;
                            if (!isSettleablePhysicalOp && !stepUsedPhysicalFallback &&
                                (op == "invoke" || op == "select" || op == "toggle" || op == "check" || op == "uncheck"))
                            {
                                Dictionary<string, object> nextNormStep = NormalizeBatchStep(rawSteps[i + 1]);
                                string nextRawOp = nextNormStep != null
                                    ? GetStringParam(nextNormStep, "action", GetStringParam(nextNormStep, "op", GetStringParam(nextNormStep, "type", ""))).Trim().ToLowerInvariant()
                                    : "";
                                bool nextIsUiaAction = (nextRawOp == "invoke" || nextRawOp == "select" || nextRawOp == "toggle" || nextRawOp == "check" || nextRawOp == "uncheck");
                                bool nextIsExplicitPhysical =
                                    nextRawOp == "drag_and_drop" || nextRawOp == "drag" ||
                                    nextRawOp == "click" || nextRawOp == "click_at" ||
                                    nextRawOp == "double_click" || nextRawOp == "right_click" || nextRawOp == "middle_click" ||
                                    nextRawOp == "physical_click" || nextRawOp == "physical_type" ||
                                    nextRawOp == "mouse_down" || nextRawOp == "mouse_move" || nextRawOp == "mouse_wheel" ||
                                    nextRawOp == "key_down";
                                isUiaBeforeRealPhysical = !nextIsUiaAction && (nextIsExplicitPhysical || stepIsPhysical[i + 1]);
                            }
                            if (isSettleablePhysicalOp || isUiaBeforeRealPhysical)
                            {
                                SleepShortMs(15);
                            }
                        }
                    }
                }
                }
                finally
                {
                    CloseOuterPhysicalBatchScope(ref outerPhysSnap, ref outerLockScope, batchKeepPopupOpen && HasRealPopupWindow(batchSpawnedWindows));
                }

                if (IsPanicStopRequested())
                {
                    sw.Stop();
                    Dictionary<string, object> abortRes = BuildAbortedResponse("cu_batch", resolvedBatchHwnd, before, sw.ElapsedMilliseconds);
                    abortRes["steps_executed"] = stepResults.Count;
                    abortRes["steps_total"] = rawSteps.Count;
                    abortRes["results"] = stepResults;
                    return abortRes;
                }

                if (resolvedBatchHwnd == IntPtr.Zero)
                {
                    resolvedBatchHwnd = ResolveWindowHwnd(p);
                    if (resolvedBatchHwnd == IntPtr.Zero)
                    {
                        resolvedBatchHwnd = ResolveBatchFallbackHwnd(rawSteps);
                    }
                }

                Dictionary<string, object> snapAfterRes = null;
                Dictionary<string, object> popupSnapRes = null;
                IntPtr newestPopupHwnd = IntPtr.Zero;
                if (batchSpawnedWindows.Count > 0)
                {
                    for (int bi = batchSpawnedWindows.Count - 1; bi >= 0; bi--)
                    {
                        IntPtr bh = ExtractWindowHwndFromDict(batchSpawnedWindows[bi]);
                        if (bh != IntPtr.Zero && NativeMethods.IsWindow(bh) && NativeMethods.IsWindowVisible(bh))
                        {
                            string cls = (batchSpawnedWindows[bi].ContainsKey("class_name") && batchSpawnedWindows[bi]["class_name"] != null)
                                ? batchSpawnedWindows[bi]["class_name"].ToString()
                                : NativeMethods.GetWindowClass(bh);
                            if (!string.Equals(cls, "SysShadow", StringComparison.OrdinalIgnoreCase) &&
                                !string.Equals(cls, "tooltips_class32", StringComparison.OrdinalIgnoreCase))
                            {
                                newestPopupHwnd = bh;
                                break;
                            }
                            if (newestPopupHwnd == IntPtr.Zero) newestPopupHwnd = bh;
                        }
                    }
                    if (newestPopupHwnd != IntPtr.Zero)
                    {
                        popupSnapRes = BuildPopupSnapshotResult(newestPopupHwnd, p);
                    }
                }

                IntPtr snapTargetHwnd = (activeBatchHwnd != IntPtr.Zero && NativeMethods.IsWindow(activeBatchHwnd))
                    ? activeBatchHwnd
                    : resolvedBatchHwnd;
                bool forceSnapshotForExpect = stoppedOnExpect && snapTargetHwnd != IntPtr.Zero && NativeMethods.IsWindow(snapTargetHwnd);
                if (snapshotAfter || forceSnapshotForExpect)
                {
                    if (HasPopulatedPopupNodes(popupSnapRes))
                    {
                        snapAfterRes = BuildPopupRedirectedSnapshotAfterSummary(snapTargetHwnd, popupSnapRes);
                    }
                    else
                    {
                        Dictionary<string, object> batchSnapParams = new Dictionary<string, object>(p);
                        bool hasExplicitOnlyInteractive =
                            (p.ContainsKey("only_interactive") && p["only_interactive"] != null) ||
                            HasOptionInSnapshotAfterOptions(p, "only_interactive");
                        bool hasExplicitCompact =
                            (p.ContainsKey("compact") && p["compact"] != null) ||
                            HasOptionInSnapshotAfterOptions(p, "compact");

                        if (!hasExplicitOnlyInteractive) batchSnapParams["only_interactive"] = true;
                        if (!hasExplicitCompact) batchSnapParams["compact"] = true;
                        snapAfterRes = BuildSnapshotAfterResult(batchSnapParams, snapTargetHwnd, lastExecutedRefId);
                    }
                }

                Dictionary<string, object> screenshotAfterRes = null;
                if (screenshotAfter && resolvedBatchHwnd != IntPtr.Zero && NativeMethods.IsWindow(resolvedBatchHwnd))
                {
                    screenshotAfterRes = CaptureScreenshotAfterResult(p, resolvedBatchHwnd);
                }

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = allOk;
                if (resolvedBatchHwnd != IntPtr.Zero)
                {
                    res["hwnd"] = FormatHwnd(resolvedBatchHwnd);
                }
                if (autoUnminimized)
                {
                    res["auto_unminimized"] = true;
                }
                if (stoppedOnPopup)
                {
                    res["stopped_on_popup"] = true;
                }
                if (stoppedOnExpect)
                {
                    res["stopped_on_expect"] = true;
                }
                if (stoppedOnWaitTimeout)
                {
                    res["stopped_on_wait_timeout"] = true;
                }
                if (failedStepIndex >= 0)
                {
                    res["failed_step_index"] = failedStepIndex;
                }
                res["steps_executed"] = stoppedOnPopup ? stoppedStepsExecuted : stepResults.Count;
                res["steps_total"] = rawSteps.Count;
                if (failedCount > 0)
                {
                    res["failed"] = failedCount;
                }
                if (!allOk)
                {
                    if (!string.IsNullOrEmpty(firstErrorCode))
                    {
                        res["error_code"] = firstErrorCode;
                    }
                    if (!string.IsNullOrEmpty(firstRecoveryHint))
                    {
                        res["recovery_hint"] = firstRecoveryHint;
                    }
                    if (firstRealitySnapshot != null)
                    {
                        res["reality_snapshot"] = firstRealitySnapshot;
                    }
                }
                res["results"] = stepResults;
                if (batchSpawnedWindows.Count > 0)
                {
                    res["spawned_windows"] = batchSpawnedWindows;
                }
                if (snapAfterRes != null)
                {
                    res["snapshot_after"] = snapAfterRes;
                }
                if (screenshotAfterRes != null)
                {
                    res["screenshot_after"] = screenshotAfterRes;
                }
                if (popupSnapRes != null)
                {
                    res["popup_snapshot"] = popupSnapRes;
                }
                PromoteBlockingDialogFromChildSnapshots(res);
                if (batchSpawnedWindows.Count > 0 && newestPopupHwnd != IntPtr.Zero)
                {
                    res["hint"] = "Popup aperto (hwnd=" + FormatHwnd(newestPopupHwnd) + "): invoca direttamente il ref_id desiderato da popup_snapshot con cu_run.";
                }
                if (stoppedBlockingModalHwnd != IntPtr.Zero && !res.ContainsKey("blocking_modal"))
                {
                    string mHwndStr = FormatHwnd(stoppedBlockingModalHwnd);
                    string mTitle = NativeMethods.GetWindowTitle(stoppedBlockingModalHwnd);
                    string mClass = NativeMethods.GetWindowClass(stoppedBlockingModalHwnd);
                    Dictionary<string, object> modalInfo = new Dictionary<string, object>();
                    modalInfo["hwnd"] = mHwndStr;
                    modalInfo["title"] = mTitle;
                    modalInfo["class_name"] = mClass;
                    res["blocking_modal"] = modalInfo;
                    if (!res.ContainsKey("hint"))
                    {
                        res["hint"] = "ATTENZIONE: dialog modale bloccante attiva (" + mHwndStr + " | " + mTitle + "): chiama cu_inspect(mode:'snapshot', hwnd='" + mHwndStr + "') per interagire con essa.";
                    }
                }
                if (allOk && !stoppedOnPopup && stepResults.Count > 0 && resolvedBatchHwnd != IntPtr.Zero)
                {
                    Dictionary<string, object> lastCompactStep = stepResults[stepResults.Count - 1];
                    string lastStepOp = lastCompactStep != null && lastCompactStep.ContainsKey("op") && lastCompactStep["op"] != null
                        ? lastCompactStep["op"].ToString()
                        : "";
                    if (string.Equals(lastStepOp, "close_window", StringComparison.Ordinal) || lastStepWasCloseIntent)
                    {
                        EnrichPostCloseSituation(res, resolvedBatchHwnd, null, p);
                    }
                }
                if (!res.ContainsKey("hint") && !res.ContainsKey("post_action_alert"))
                {
                    AttachBlockingModalWarning(res, resolvedBatchHwnd);
                }
                AttachEgressStateDelta(res, batchPreState, resolvedBatchHwnd, IntPtr.Zero, "batch", null);
                EvaluatePendingAndCoachGuards(res, batchPreState, null, resolvedBatchHwnd, "batch", p, null, true, batchHadSaveIntent);
                AttachAntiHallucinationTelemetry(res, "UIA_BatchPipeline", sw.ElapsedMilliseconds, resolvedBatchHwnd, before);
                return res;
            }
            finally
            {
                if (batchNeedsActiveOp) EndActiveOperation();
            }
        }
    }
}
