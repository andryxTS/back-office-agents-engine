// ============================================================================
// Module 13/13: Engine/FacilitatorLayer.cs
// Deterministic Facilitator Middleware:
//  - Zero-Focus Native Window Management (move_window, resize_window, window_state)
//  - Smart Unambiguous Ref Auto-Resolution & Did-You-Mean Candidates
//  - Post-Close Modal & In-Window Dialog Situation Analyzer (Safe Drafts Compliant)
//  - Pre-Existing Content Awareness on Launch/Reuse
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

namespace Antigravity.ComputerUse
{
    internal sealed partial class WorkerEngine
    {
        private static readonly string[] FacilitatorModalButtonTokens = new string[]
        {
            "non salvare",
            "don't save",
            "dont save",
            "annulla",
            "cancel",
            "salva",
            "save",
            "discard",
            "conferma",
            "elimina",
            "riprova",
            "ignora",
            "continua",
            "yes",
            "ok",
            "sì",
            "no"
        };

        private static readonly string[] FacilitatorStrongModalTokens = new string[]
        {
            "non salvare",
            "don't save",
            "dont save",
            "annulla",
            "cancel",
            "discard",
            "conferma",
            "elimina",
            "riprova",
            "ignora",
            "yes",
            "sì",
            "no"
        };

        private static bool IsCloseButtonLabel(string matchedName, string refId)
        {
            string n = (matchedName ?? "").Trim().ToLowerInvariant();
            string r = (refId ?? "").Trim().ToLowerInvariant();
            return n == "chiudi" ||
                   n == "close" ||
                   n == "chiudi finestra" ||
                   n == "close window" ||
                   r.EndsWith(":btn_chiudi", StringComparison.Ordinal) ||
                   r.EndsWith(":btn_close", StringComparison.Ordinal) ||
                   r == "btn_chiudi" ||
                   r == "btn_close";
        }

        private static bool HasExplicitIntParam(Dictionary<string, object> p, string key)
        {
            if (p == null || string.IsNullOrEmpty(key) || !p.ContainsKey(key) || p[key] == null)
            {
                return false;
            }
            string raw = p[key].ToString().Trim();
            if (raw.Length == 0) return false;
            double d;
            return double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out d);
        }

        private static int ReadFirstExplicitIntParam(Dictionary<string, object> p, string key1, string key2, int fallbackVal)
        {
            if (HasExplicitIntParam(p, key1))
            {
                return GetIntParam(p, key1, fallbackVal);
            }
            if (!string.IsNullOrEmpty(key2) && HasExplicitIntParam(p, key2))
            {
                return GetIntParam(p, key2, fallbackVal);
            }
            return fallbackVal;
        }

        // NormalizeSearchText, StripNaturalTargetPrefix and ExpandBilingualSearchTerms
        // are centralized in Facilitator/UiElementCascadeResolver.cs (Module 15/16).

        private static void WaitForWindowGeometrySettle(
            IntPtr hwnd,
            NativeMethods.RECT initialRect,
            bool requireZoomed,
            bool requireNotIconic,
            bool requireNotZoomed,
            int maxWaitMs)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd))
            {
                return;
            }

            Stopwatch settleSw = Stopwatch.StartNew();
            NativeMethods.RECT prevRect = initialRect;
            bool hasPrev = false;
            int consecutiveSame = 0;

            while (settleSw.ElapsedMilliseconds < maxWaitMs)
            {
                if (!NativeMethods.IsWindow(hwnd))
                {
                    return;
                }

                bool stateOk = true;
                if (requireZoomed && !NativeMethods.IsZoomed(hwnd)) stateOk = false;
                if (requireNotIconic && NativeMethods.IsIconic(hwnd)) stateOk = false;
                if (requireNotZoomed && NativeMethods.IsZoomed(hwnd)) stateOk = false;

                NativeMethods.RECT curRect;
                bool gotRect = NativeMethods.GetWindowRect(hwnd, out curRect);
                bool rectChanged = gotRect &&
                    (curRect.Left != initialRect.Left ||
                     curRect.Top != initialRect.Top ||
                     curRect.Right != initialRect.Right ||
                     curRect.Bottom != initialRect.Bottom);

                if (stateOk && rectChanged)
                {
                    if (hasPrev &&
                        curRect.Left == prevRect.Left &&
                        curRect.Top == prevRect.Top &&
                        curRect.Right == prevRect.Right &&
                        curRect.Bottom == prevRect.Bottom)
                    {
                        consecutiveSame++;
                    }
                    else
                    {
                        prevRect = curRect;
                        hasPrev = true;
                        consecutiveSame = 1;
                    }

                    if (consecutiveSame >= 2)
                    {
                        break;
                    }
                }
                else
                {
                    hasPrev = false;
                    consecutiveSame = 0;
                }

                Thread.Sleep(20);
            }

            if (NativeMethods.IsWindow(hwnd))
            {
                Thread.Sleep(40);
            }
        }

        private Dictionary<string, object> ExecuteWindowManagement(string action, Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            string normAct = (action ?? "").Trim().ToLowerInvariant();
            if (normAct == "move" || normAct == "move_to_monitor" ||
                normAct == "move_resize" || normAct == "set_bounds" || normAct == "reposition")
            {
                normAct = "move_window";
            }
            else if (normAct == "resize")
            {
                normAct = "resize_window";
            }
            else if (normAct == "maximize" || normAct == "minimize" || normAct == "restore")
            {
                if (p != null && (!p.ContainsKey("state") || p["state"] == null || p["state"].ToString().Trim().Length == 0))
                {
                    p["state"] = normAct;
                }
                normAct = "window_state";
            }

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
                return BuildStructuredActionError(
                    normAct,
                    "WINDOW_NOT_FOUND",
                    normAct + ": target window not found or invalid hwnd.",
                    "Specifica hwnd, process o title_contains validi (es. da cu_observe).",
                    targetWindowHwnd,
                    before,
                    inBatch,
                    sw);
            }

            if (normAct == "move_window")
            {
                NativeMethods.RECT curRect;
                if (!NativeMethods.GetWindowRect(targetWindowHwnd, out curRect))
                {
                    return BuildStructuredActionError(
                        "move_window",
                        "MOVE_WINDOW_FAILED",
                        "GetWindowRect failed for hwnd " + FormatHwnd(targetWindowHwnd) + ".",
                        "Verifica che la finestra esista ancora con cu_observe.",
                        targetWindowHwnd,
                        before,
                        inBatch,
                        sw);
                }

                if (NativeMethods.IsIconic(targetWindowHwnd) || NativeMethods.IsZoomed(targetWindowHwnd))
                {
                    NativeMethods.ShowWindow(targetWindowHwnd, NativeMethods.SW_SHOWNOACTIVATE);
                    Thread.Sleep(35);
                    NativeMethods.GetWindowRect(targetWindowHwnd, out curRect);
                }

                int curW = Math.Max(1, curRect.Right - curRect.Left);
                int curH = Math.Max(1, curRect.Bottom - curRect.Top);

                bool hasMonitor = HasExplicitIntParam(p, "monitor");
                int monitorIdx = hasMonitor ? GetIntParam(p, "monitor", 1) : 0;
                if (hasMonitor && monitorIdx == 0)
                {
                    monitorIdx = 1;
                }

                bool hasX = HasExplicitIntParam(p, "x");
                bool hasY = HasExplicitIntParam(p, "y");
                int reqX = hasX ? GetIntParam(p, "x", curRect.Left) : curRect.Left;
                int reqY = hasY ? GetIntParam(p, "y", curRect.Top) : curRect.Top;

                bool hasW = HasExplicitIntParam(p, "width") || HasExplicitIntParam(p, "w");
                bool hasH = HasExplicitIntParam(p, "height") || HasExplicitIntParam(p, "h");
                int reqW = ReadFirstExplicitIntParam(p, "width", "w", curW);
                int reqH = ReadFirstExplicitIntParam(p, "height", "h", curH);

                int newW = curW;
                int newH = curH;
                int newX = reqX;
                int newY = reqY;
                List<Dictionary<string, object>> monitors = EnumerateMonitors(null);

                if (hasMonitor)
                {
                    if (monitors == null || monitors.Count == 0 || monitorIdx < 1 || monitorIdx > monitors.Count)
                    {
                        int maxMon = monitors != null ? monitors.Count : 0;
                        return BuildStructuredActionError(
                            "move_window",
                            "MONITOR_OUT_OF_RANGE",
                            "Monitor index " + monitorIdx.ToString(CultureInfo.InvariantCulture) + " is out of range (available: 1.." + maxMon.ToString(CultureInfo.InvariantCulture) + ").",
                            "Usa un indice monitor valido da 1 a " + maxMon.ToString(CultureInfo.InvariantCulture) + " (vedi monitors in cu_observe).",
                            targetWindowHwnd,
                            before,
                            inBatch,
                            sw);
                    }

                    Dictionary<string, object> mon = monitors[monitorIdx - 1];
                    Dictionary<string, object> workArea = AsStringDict(mon.ContainsKey("work_area_rect") ? mon["work_area_rect"] : null);
                    if (workArea == null)
                    {
                        workArea = AsStringDict(mon.ContainsKey("rc_work") ? mon["rc_work"] : null);
                    }
                    int workLeft = GetIntParam(workArea, "left", 0);
                    int workTop = GetIntParam(workArea, "top", 0);
                    int workW = Math.Max(200, GetIntParam(workArea, "width", 1920));
                    int workH = Math.Max(200, GetIntParam(workArea, "height", 1080));

                    newW = hasW && reqW > 0 ? Math.Min(reqW, workW) : Math.Min(curW, workW);
                    newH = hasH && reqH > 0 ? Math.Min(reqH, workH) : Math.Min(curH, workH);
                    newX = hasX ? (workLeft + reqX) : (workLeft + Math.Max(0, (workW - newW) / 2));
                    newY = hasY ? (workTop + reqY) : (workTop + Math.Max(0, (workH - newH) / 2));
                }
                else
                {
                    if (!hasX && !hasY && !hasW && !hasH)
                    {
                        return BuildStructuredActionError(
                            "move_window",
                            "INVALID_MOVE_PARAMS",
                            "move_window requires 'monitor' or 'x'/'y' coordinates.",
                            "Specifica monitor (es. monitor: 2) oppure x, y.",
                            targetWindowHwnd,
                            before,
                            inBatch,
                            sw);
                    }
                    newW = (hasW && reqW > 0) ? reqW : curW;
                    newH = (hasH && reqH > 0) ? reqH : curH;
                }

                bool keepSize = (newW == curW && newH == curH && !hasW && !hasH);
                uint swpFlags = NativeMethods.SWP_NOZORDER | NativeMethods.SWP_NOACTIVATE;
                if (keepSize)
                {
                    swpFlags |= NativeMethods.SWP_NOSIZE;
                }

                bool moved = NativeMethods.SetWindowPos(targetWindowHwnd, IntPtr.Zero, newX, newY, newW, newH, swpFlags);
                if (!moved)
                {
                    return BuildStructuredActionError(
                        "move_window",
                        "MOVE_WINDOW_FAILED",
                        "SetWindowPos failed for hwnd " + FormatHwnd(targetWindowHwnd) + ".",
                        "La finestra potrebbe avere privilegi elevati o essere bloccata.",
                        targetWindowHwnd,
                        before,
                        inBatch,
                        sw);
                }

                if (hasMonitor && GetMonitorIndexForWindow(targetWindowHwnd, monitors) != monitorIdx)
                {
                    Thread.Sleep(30);
                    NativeMethods.SetWindowPos(targetWindowHwnd, IntPtr.Zero, newX, newY, newW, newH, swpFlags);
                }

                NativeMethods.RECT afterRect;
                NativeMethods.GetWindowRect(targetWindowHwnd, out afterRect);
                int finalMonitor = GetMonitorIndexForWindow(targetWindowHwnd, monitors);

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["action"] = "move_window";
                res["hwnd"] = FormatHwnd(targetWindowHwnd);
                res["rect_after"] = BuildRectDict(afterRect.Left, afterRect.Top, afterRect.Right, afterRect.Bottom);
                if (finalMonitor > 0)
                {
                    res["monitor_index"] = finalMonitor;
                }
                if (inBatch)
                {
                    res["method_used"] = "Win32_SetWindowPos_ZeroFocus";
                    res["duration_ms"] = sw.ElapsedMilliseconds;
                    res["focus_stolen"] = false;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(res, "Win32_SetWindowPos_ZeroFocus", sw.ElapsedMilliseconds, targetWindowHwnd, before);
                    res["focus_stolen"] = false;
                }
                return res;
            }

            if (normAct == "resize_window")
            {
                int reqW = ReadFirstExplicitIntParam(p, "width", "w", 0);
                int reqH = ReadFirstExplicitIntParam(p, "height", "h", 0);
                if (reqW <= 0 || reqH <= 0)
                {
                    return BuildStructuredActionError(
                        "resize_window",
                        "INVALID_RESIZE_PARAMS",
                        "resize_window requires positive 'width' and 'height'.",
                        "Specifica width e height positivi (es. width: 1024, height: 768).",
                        targetWindowHwnd,
                        before,
                        inBatch,
                        sw);
                }

                NativeMethods.RECT initialRect;
                bool gotInitialRect = NativeMethods.GetWindowRect(targetWindowHwnd, out initialRect);
                bool wasIconicBeforeResize = NativeMethods.IsIconic(targetWindowHwnd);
                bool wasZoomedBeforeResize = NativeMethods.IsZoomed(targetWindowHwnd);
                bool alreadyAtTargetSize = gotInitialRect &&
                    !wasIconicBeforeResize &&
                    !wasZoomedBeforeResize &&
                    Math.Abs((initialRect.Right - initialRect.Left) - reqW) <= 2 &&
                    Math.Abs((initialRect.Bottom - initialRect.Top) - reqH) <= 2;

                if (!alreadyAtTargetSize)
                {
                    if (wasIconicBeforeResize || wasZoomedBeforeResize)
                    {
                        NativeMethods.ShowWindow(targetWindowHwnd, NativeMethods.SW_SHOWNOACTIVATE);
                        Thread.Sleep(35);
                    }

                    uint swpFlags = NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOZORDER | NativeMethods.SWP_NOACTIVATE;
                    bool resized = NativeMethods.SetWindowPos(targetWindowHwnd, IntPtr.Zero, 0, 0, reqW, reqH, swpFlags);
                    if (!resized)
                    {
                        return BuildStructuredActionError(
                            "resize_window",
                            "RESIZE_WINDOW_FAILED",
                            "SetWindowPos resize failed for hwnd " + FormatHwnd(targetWindowHwnd) + ".",
                            "La finestra potrebbe avere dimensione minima/fissa o privilegi elevati.",
                            targetWindowHwnd,
                            before,
                            inBatch,
                            sw);
                    }

                    WaitForWindowGeometrySettle(targetWindowHwnd, initialRect, false, true, true, 280);
                }

                NativeMethods.RECT afterRect;
                NativeMethods.GetWindowRect(targetWindowHwnd, out afterRect);

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["action"] = "resize_window";
                res["hwnd"] = FormatHwnd(targetWindowHwnd);
                res["rect_after"] = BuildRectDict(afterRect.Left, afterRect.Top, afterRect.Right, afterRect.Bottom);
                if (inBatch)
                {
                    res["method_used"] = "Win32_SetWindowPos_Resize_ZeroFocus";
                    res["duration_ms"] = sw.ElapsedMilliseconds;
                    res["focus_stolen"] = false;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(res, "Win32_SetWindowPos_Resize_ZeroFocus", sw.ElapsedMilliseconds, targetWindowHwnd, before);
                    res["focus_stolen"] = false;
                }
                return res;
            }

            // window_state (minimize / maximize / restore / focus)
            string stateReq = GetStringParam(p, "state", "restore").Trim().ToLowerInvariant();
            if (stateReq.Length == 0) stateReq = "restore";
            if (stateReq == "normal" || stateReq == "restored")
            {
                stateReq = "restore";
            }
            else if (stateReq == "activate")
            {
                stateReq = "focus";
            }
            else if (stateReq == "minimized")
            {
                stateReq = "minimize";
            }
            else if (stateReq == "maximized")
            {
                stateReq = "maximize";
            }
            if (stateReq != "minimize" && stateReq != "maximize" && stateReq != "restore" && stateReq != "focus")
            {
                return BuildStructuredActionError(
                    "window_state",
                    "INVALID_WINDOW_STATE",
                    "Unsupported window_state '" + stateReq + "'. Expected 'minimize', 'maximize', 'restore', or 'focus'.",
                    "Usa state: 'minimize' | 'maximize' | 'restore' | 'focus'.",
                    targetWindowHwnd,
                    before,
                    inBatch,
                    sw);
            }

            string targetClsBeforeState = NativeMethods.GetWindowClass(targetWindowHwnd);
            TrackKnownWindowMetadata(targetWindowHwnd, targetClsBeforeState, null);
            TrackWindowMinimizedState(targetWindowHwnd, stateReq == "minimize");

            bool wasIconic = NativeMethods.IsIconic(targetWindowHwnd);
            bool wasZoomed = NativeMethods.IsZoomed(targetWindowHwnd);
            NativeMethods.RECT stateInitialRect;
            NativeMethods.GetWindowRect(targetWindowHwnd, out stateInitialRect);

            bool okShow = true;
            bool focusActivated = false;
            IntPtr fgAfterFocus = IntPtr.Zero;
            string stateMethodUsed = "Win32_ShowWindowAsync";

            if (stateReq == "focus")
            {
                stateMethodUsed = "Win32_RestoreForegroundWindowSafe";
                if (_focusTelemetry != null)
                {
                    _focusTelemetry.ClearLaunchBackgroundGuard();
                }

                // Restore ONLY if minimized; NEVER call SW_RESTORE on a zoomed/maximized window.
                if (wasIconic)
                {
                    bool restoredFromIconic = NativeMethods.ShowWindowAsync(targetWindowHwnd, NativeMethods.SW_RESTORE);
                    if (restoredFromIconic)
                    {
                        WaitForWindowGeometrySettle(targetWindowHwnd, stateInitialRect, false, true, false, 280);
                    }
                }

                focusActivated = NativeMethods.RestoreForegroundWindowSafe(targetWindowHwnd, true, false);
                if (!focusActivated)
                {
                    Thread.Sleep(25);
                    stateMethodUsed = "Win32_RestoreForegroundWindowSafe_TopmostBounce";
                    focusActivated = NativeMethods.RestoreForegroundWindowSafe(targetWindowHwnd, true, true);
                }
                fgAfterFocus = NativeMethods.GetForegroundWindow();
                bool isFgMatched = (fgAfterFocus == targetWindowHwnd) || NativeMethods.IsForegroundMatchingWindow(fgAfterFocus, targetWindowHwnd);
                okShow = focusActivated || isFgMatched;
            }
            else
            {
                int cmdShow = NativeMethods.SW_SHOWNOACTIVATE;
                if (stateReq == "minimize")
                {
                    cmdShow = NativeMethods.SW_SHOWMINNOACTIVE;
                }
                else if (stateReq == "maximize")
                {
                    cmdShow = NativeMethods.SW_MAXIMIZE;
                }

                bool alreadyInState =
                    (stateReq == "maximize" && wasZoomed) ||
                    (stateReq == "restore" && !wasZoomed && !wasIconic) ||
                    (stateReq == "minimize" && wasIconic);

                if (!alreadyInState)
                {
                    okShow = NativeMethods.ShowWindowAsync(targetWindowHwnd, cmdShow);
                    if (okShow)
                    {
                        if (stateReq == "maximize")
                        {
                            WaitForWindowGeometrySettle(targetWindowHwnd, stateInitialRect, true, true, false, 280);
                        }
                        else if (stateReq == "restore")
                        {
                            WaitForWindowGeometrySettle(targetWindowHwnd, stateInitialRect, false, true, true, 280);
                        }
                        else
                        {
                            Thread.Sleep(50);
                        }
                    }
                }
            }

            NativeMethods.RECT finalRect;
            NativeMethods.GetWindowRect(targetWindowHwnd, out finalRect);

            sw.Stop();
            Dictionary<string, object> stateRes = new Dictionary<string, object>();
            stateRes["ok"] = okShow;
            stateRes["action"] = "window_state";
            stateRes["state"] = stateReq;
            stateRes["hwnd"] = FormatHwnd(targetWindowHwnd);
            bool isIconicNow = NativeMethods.IsIconic(targetWindowHwnd);
            bool isZoomedNow = NativeMethods.IsZoomed(targetWindowHwnd);
            if (wasIconic) stateRes["was_iconic"] = true;
            if (wasZoomed || stateReq == "focus") stateRes["was_zoomed"] = wasZoomed;
            if (isIconicNow) stateRes["is_iconic"] = true;
            if (isZoomedNow || stateReq == "focus") stateRes["is_zoomed"] = isZoomedNow;
            if (stateReq == "focus")
            {
                bool isFgNow = (fgAfterFocus == targetWindowHwnd) || NativeMethods.IsForegroundMatchingWindow(fgAfterFocus, targetWindowHwnd);
                stateRes["activated"] = focusActivated;
                stateRes["foreground_after"] = FormatHwnd(fgAfterFocus);
                stateRes["is_foreground"] = isFgNow;
                if (!isFgNow)
                {
                    int zAfterFocus = 0;
                    string occludedByAfterFocus = null;
                    EvaluateWindowOcclusionForBitBlt(targetWindowHwnd, finalRect, out zAfterFocus, out occludedByAfterFocus);
                    stateRes["target_z_order_after"] = zAfterFocus;
                    stateRes["unoccluded"] = (zAfterFocus == 0);
                    if (!string.IsNullOrEmpty(occludedByAfterFocus))
                    {
                        stateRes["occluded_by"] = occludedByAfterFocus;
                    }
                    if (zAfterFocus == 0)
                    {
                        stateRes["hint"] = "Window did not take OS keyboard foreground (still '" + BuildWindowBriefString(fgAfterFocus) + "'), but TOPMOST->NOTOPMOST bounce lifted it to Z-order 0 (unoccluded=true). You can now call cu_screenshot(hwnd) directly.";
                    }
                    else
                    {
                        string occDesc = !string.IsNullOrEmpty(occludedByAfterFocus) ? occludedByAfterFocus : BuildWindowBriefString(fgAfterFocus);
                        string focusHint = "Focus activation failed and target window is still occluded by '" + occDesc + "' (target_z_order_after=" + zAfterFocus.ToString(CultureInfo.InvariantCulture) + "). Do NOT retry cu_screenshot blindly: minimize or move_window the occluding window, move_window/resize_window the target to a free monitor/region, or ask the user to bring it to front.";
                        stateRes["hint"] = focusHint;
                        stateRes["recovery_hint"] = focusHint;
                    }
                }
            }
            stateRes["rect_after"] = BuildRectDict(finalRect.Left, finalRect.Top, finalRect.Right, finalRect.Bottom);
            if (inBatch)
            {
                stateRes["method_used"] = stateMethodUsed;
                stateRes["duration_ms"] = sw.ElapsedMilliseconds;
                stateRes["focus_stolen"] = ((stateReq == "maximize" || stateReq == "focus") && before != null && before.ForegroundHwnd != NativeMethods.GetForegroundWindow());
            }
            else
            {
                AttachAntiHallucinationTelemetry(stateRes, stateMethodUsed, sw.ElapsedMilliseconds, targetWindowHwnd, before);
            }
            return stateRes;
        }

        private bool TryFacilitatorAutoResolveRef(
            string rawRef,
            IntPtr targetHwnd,
            string action,
            out CachedElementEntry resolvedEntry,
            out string resolvedNote)
        {
            resolvedEntry = null;
            resolvedNote = null;

            if (string.IsNullOrWhiteSpace(rawRef) || targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return false;
            }
            if (IsCriticalDestructiveTarget(rawRef))
            {
                return false;
            }

            SnapshotSession latestSession = null;
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                SnapshotSession s = _snapshots[i];
                if (s != null && s.WindowHwnd == targetHwnd && s.Entries != null && s.Entries.Count > 0)
                {
                    latestSession = s;
                    break;
                }
            }
            if (latestSession == null)
            {
                return false;
            }

            string needle = rawRef.Trim();
            int colonIdx = needle.IndexOf(':');
            if (needle.StartsWith("@", StringComparison.Ordinal) && colonIdx > 0 && colonIdx + 1 < needle.Length)
            {
                needle = needle.Substring(colonIdx + 1).Trim();
            }
            else if (needle.StartsWith("@", StringComparison.Ordinal))
            {
                needle = needle.Substring(1).Trim();
            }
            if (needle.Length == 0)
            {
                return false;
            }

            string needleSpaced = needle.Replace('_', ' ').Trim();
            string needleNorm = NormalizeSearchText(needle);
            string needleSpacedNorm = NormalizeSearchText(needleSpaced);
            string needleStripped = StripNaturalTargetPrefix(needleSpacedNorm);
            List<string> bilingualTerms = ExpandBilingualSearchTerms(needleSpaced);

            List<CachedElementEntry> matches = new List<CachedElementEntry>();
            List<CachedElementEntry> strippedMatches = new List<CachedElementEntry>();
            List<CachedElementEntry> bilingualMatches = new List<CachedElementEntry>();
            for (int i = 0; i < latestSession.Entries.Count; i++)
            {
                CachedElementEntry cand = latestSession.Entries[i];
                if (cand == null || cand.ElementPtr == IntPtr.Zero) continue;

                string candNameNorm = !string.IsNullOrEmpty(cand.Name) ? NormalizeSearchText(cand.Name) : "";
                bool hit =
                    (!string.IsNullOrEmpty(cand.SemanticKey) && string.Equals(cand.SemanticKey, needle, StringComparison.OrdinalIgnoreCase)) ||
                    (!string.IsNullOrEmpty(cand.LegacyKey) && string.Equals(cand.LegacyKey, needle, StringComparison.OrdinalIgnoreCase)) ||
                    (!string.IsNullOrEmpty(cand.AutomationId) && string.Equals(cand.AutomationId, needle, StringComparison.OrdinalIgnoreCase)) ||
                    (candNameNorm.Length > 0 &&
                     (string.Equals(candNameNorm, needleNorm, StringComparison.Ordinal) ||
                      string.Equals(candNameNorm, needleSpacedNorm, StringComparison.Ordinal)));

                if (hit)
                {
                    matches.Add(cand);
                    if (matches.Count > 1)
                    {
                        return false;
                    }
                }
                else if (candNameNorm.Length > 0)
                {
                    int tier;
                    int sc = ScoreElementNameCascade(cand.Name, needleSpacedNorm, needleStripped, bilingualTerms, out tier);
                    if (sc >= 800)
                    {
                        if (tier == 1)
                        {
                            strippedMatches.Add(cand);
                        }
                        else if (tier == 2)
                        {
                            bilingualMatches.Add(cand);
                        }
                    }
                }
            }

            if (matches.Count == 0 && strippedMatches.Count == 1)
            {
                matches.Add(strippedMatches[0]);
            }
            else if (matches.Count == 0 && strippedMatches.Count == 0 && bilingualMatches.Count == 1)
            {
                matches.Add(bilingualMatches[0]);
            }

            if (matches.Count == 1)
            {
                CachedElementEntry single = matches[0];
                if (IsCriticalDestructiveTarget(single.Name) || IsCriticalDestructiveTarget(single.AutomationId))
                {
                    return false;
                }
                resolvedEntry = single;
                resolvedNote = "auto_resolved_from:" + rawRef;
                return true;
            }
            return false;
        }

        private List<string> BuildDidYouMeanCandidates(string query, IntPtr targetHwnd, int maxItems = 3)
        {
            List<string> results = new List<string>();
            if (maxItems <= 0 || _snapshots == null || _snapshots.Count == 0)
            {
                return results;
            }

            string rawQuery = (query ?? "").Trim();
            int colonIdx = rawQuery.IndexOf(':');
            if (rawQuery.StartsWith("@", StringComparison.Ordinal) && colonIdx > 0 && colonIdx + 1 < rawQuery.Length)
            {
                rawQuery = rawQuery.Substring(colonIdx + 1).Trim();
            }
            if (rawQuery.Length == 0)
            {
                return results;
            }

            string qLow = NormalizeSearchText(rawQuery);
            string qStripped = StripNaturalTargetPrefix(qLow);
            bool hasQStripped = qStripped.Length > 0 && !string.Equals(qStripped, qLow, StringComparison.Ordinal);
            List<string> qBilingual = ExpandBilingualSearchTerms(rawQuery);
            string[] tokens = qLow.Split(new char[] { '_', ' ', '-', ':', '.', '/' }, StringSplitOptions.RemoveEmptyEntries);
            SnapshotSession session = null;
            if (targetHwnd != IntPtr.Zero)
            {
                for (int i = _snapshots.Count - 1; i >= 0; i--)
                {
                    if (_snapshots[i] != null && _snapshots[i].WindowHwnd == targetHwnd && _snapshots[i].Entries.Count > 0)
                    {
                        session = _snapshots[i];
                        break;
                    }
                }
            }
            if (session == null && targetHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetHwnd))
            {
                // Populate a fast lightweight interactive snapshot so did_you_mean always returns clickable ref_ids
                try
                {
                    Dictionary<string, object> mini = new Dictionary<string, object>();
                    mini["hwnd"] = FormatHwnd(targetHwnd);
                    mini["interactive_only"] = true;
                    mini["compact"] = true;
                    mini["diff"] = false;
                    mini["max_nodes"] = 60;
                    mini["max_bytes"] = 4096;
                    mini["auto_restore_minimized"] = false;
                    HandleSnapshot(mini);
                    for (int i = _snapshots.Count - 1; i >= 0; i--)
                    {
                        if (_snapshots[i] != null && _snapshots[i].WindowHwnd == targetHwnd && _snapshots[i].Entries.Count > 0)
                        {
                            session = _snapshots[i];
                            break;
                        }
                    }
                }
                catch
                {
                }
            }
            if (session == null)
            {
                for (int i = _snapshots.Count - 1; i >= 0; i--)
                {
                    if (_snapshots[i] != null && _snapshots[i].Entries.Count > 0)
                    {
                        session = _snapshots[i];
                        break;
                    }
                }
            }
            if (session == null)
            {
                return results;
            }

            List<KeyValuePair<int, CachedElementEntry>> scored = new List<KeyValuePair<int, CachedElementEntry>>();
            for (int i = 0; i < session.Entries.Count; i++)
            {
                CachedElementEntry cand = session.Entries[i];
                if (cand == null || string.IsNullOrEmpty(cand.RefId)) continue;

                string hayRef = NormalizeSearchText(cand.RefId ?? "");
                string hayName = NormalizeSearchText(cand.Name ?? "");
                string hayAid = NormalizeSearchText(cand.AutomationId ?? "");
                string hayRole = (cand.Role ?? "").ToLowerInvariant();

                int score = 0;
                if (hayName.IndexOf(qLow, StringComparison.Ordinal) >= 0) score += 8;
                if (hasQStripped && hayName.IndexOf(qStripped, StringComparison.Ordinal) >= 0) score += 7;
                if (hayAid.IndexOf(qLow, StringComparison.Ordinal) >= 0) score += 7;
                if (hayRef.IndexOf(qLow, StringComparison.Ordinal) >= 0) score += 6;

                for (int bi = 0; bi < qBilingual.Count; bi++)
                {
                    string bt = qBilingual[bi];
                    if (bt.Length < 2 || string.Equals(bt, qLow, StringComparison.Ordinal)) continue;
                    if (string.Equals(hayName, bt, StringComparison.Ordinal)) score += 9;
                    else if (bt.Length >= 3 && hayName.IndexOf(bt, StringComparison.Ordinal) >= 0) score += 6;
                    if (bt.Length >= 3 && hayRef.IndexOf(bt, StringComparison.Ordinal) >= 0) score += 4;
                }

                for (int t = 0; t < tokens.Length; t++)
                {
                    string tok = tokens[t];
                    if (tok.Length < 2) continue;
                    if (hayName.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 4;
                    if (hayAid.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 3;
                    if (hayRef.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 2;
                    if (hayRole.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 1;
                }

                if (score > 0)
                {
                    scored.Add(new KeyValuePair<int, CachedElementEntry>(score, cand));
                }
            }

            scored.Sort(delegate(KeyValuePair<int, CachedElementEntry> a, KeyValuePair<int, CachedElementEntry> b)
            {
                return b.Key.CompareTo(a.Key);
            });

            HashSet<string> seenRefs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < scored.Count && results.Count < maxItems; i++)
            {
                CachedElementEntry e = scored[i].Value;
                if (!seenRefs.Add(e.RefId)) continue;
                string label = !string.IsNullOrEmpty(e.Name) ? e.Name : e.AutomationId;
                results.Add(e.RefId + " (" + (e.Role ?? "") + ": '" + (label ?? "") + "')");
            }
            return results;
        }

        private static bool MatchesModalButtonName(string lowerText, string[] tokens)
        {
            if (string.IsNullOrEmpty(lowerText) || tokens == null) return false;
            string trimmed = lowerText.Trim();
            for (int i = 0; i < tokens.Length; i++)
            {
                string tok = tokens[i];
                if (string.IsNullOrEmpty(tok)) continue;
                if (tok.Length <= 3)
                {
                    if (string.Equals(trimmed, tok, StringComparison.Ordinal))
                    {
                        return true;
                    }
                }
                else if (trimmed.IndexOf(tok, StringComparison.Ordinal) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private static List<string> ExtractButtonRefsFromSnap(Dictionary<string, object> snap, bool onlyConfirmKeywords, out bool hasStrongConfirm, int maxItems = 6)
        {
            hasStrongConfirm = false;
            List<string> buttons = new List<string>();
            if (snap == null || !snap.ContainsKey("nodes") || snap["nodes"] == null)
            {
                return buttons;
            }
            IList rawNodes = snap["nodes"] as IList;
            if (rawNodes == null) return buttons;

            for (int i = 0; i < rawNodes.Count; i++)
            {
                string line = rawNodes[i] != null ? rawNodes[i].ToString() : "";
                if (line.Length == 0) continue;
                string[] parts = line.Split('|');
                if (parts.Length < 3) continue;
                string refTok = parts[0].Trim();
                string roleTok = parts[1].Trim();
                string nameTok = parts[2].Trim();
                if (!string.Equals(roleTok, "Button", StringComparison.OrdinalIgnoreCase)) continue;

                string lowName = nameTok.ToLowerInvariant();
                if (MatchesModalButtonName(lowName, FacilitatorStrongModalTokens))
                {
                    hasStrongConfirm = true;
                }
                if (onlyConfirmKeywords && !MatchesModalButtonName(lowName, FacilitatorModalButtonTokens))
                {
                    continue;
                }
                buttons.Add(refTok + " (" + nameTok + ")");
                if (buttons.Count >= maxItems) break;
            }
            return buttons;
        }

        private void EnrichPostCloseSituation(
            Dictionary<string, object> res,
            IntPtr targetWindowHwnd,
            List<Dictionary<string, object>> beforePidWindows,
            Dictionary<string, object> p)
        {
            if (res == null || targetWindowHwnd == IntPtr.Zero)
            {
                return;
            }

            bool closed = false;
            for (int poll = 0; poll < 7; poll++)
            {
                if (!NativeMethods.IsWindow(targetWindowHwnd) || !NativeMethods.IsWindowVisible(targetWindowHwnd))
                {
                    closed = true;
                    break;
                }
                if (poll < 6)
                {
                    Thread.Sleep(50);
                }
            }

            if (closed)
            {
                res["window_closed"] = true;
                res["hint"] = "Finestra chiusa e verificata.";
                return;
            }

            res["window_still_open"] = true;

            uint targetPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetWindowHwnd, out targetPid);
            List<Dictionary<string, object>> spawned = null;
            if (targetPid > 0)
            {
                List<Dictionary<string, object>> afterPidWindows = GetVisibleTopLevelWindowsByPid((int)targetPid);
                spawned = ComputeSpawnedWindows(beforePidWindows, afterPidWindows, targetWindowHwnd);
            }

            IntPtr popupHwnd = SelectNewestPopupHwnd(spawned);
            if (popupHwnd != IntPtr.Zero)
            {
                Dictionary<string, object> popupSnap = BuildPopupSnapshotResult(popupHwnd, p);
                bool unusedStrong = false;
                List<string> popupBtns = ExtractButtonRefsFromSnap(popupSnap, false, out unusedStrong, 6);

                Dictionary<string, object> alert = new Dictionary<string, object>();
                alert["event"] = "WINDOW_STILL_OPEN_MODAL_DETECTED";
                alert["modal_kind"] = "top_level_dialog";
                alert["dialog_hwnd"] = FormatHwnd(popupHwnd);
                string popDlgTitle = (NativeMethods.GetWindowTitle(popupHwnd) ?? "").Trim();
                if (popDlgTitle.Length > 0)
                {
                    alert["dialog_title"] = popDlgTitle;
                }
                if (popupBtns.Count > 0)
                {
                    alert["buttons"] = popupBtns;
                }
                res["post_action_alert"] = alert;
                if (!res.ContainsKey("popup_snapshot") || res["popup_snapshot"] == null)
                {
                    res["popup_snapshot"] = popupSnap;
                }
                res["hint"] = "ATTENZIONE: la finestra NON si e chiusa, e aperto un dialog di conferma. Usa cu_run su uno dei ref in post_action_alert.buttons.";
                EnrichCloseVerificationGuards(res, targetWindowHwnd, null);
                return;
            }

            // Check for in-window XAML/WinUI ContentDialog (e.g., Paint / Notepad Win11 "Salvare il lavoro?")
            Dictionary<string, object> miniOpts = new Dictionary<string, object>();
            miniOpts["hwnd"] = FormatHwnd(targetWindowHwnd);
            miniOpts["only_interactive"] = true;
            miniOpts["interactive_only"] = true;
            miniOpts["compact"] = true;
            miniOpts["diff"] = false;
            miniOpts["max_bytes"] = 4096;
            miniOpts["max_nodes"] = 50;
            miniOpts["auto_restore_minimized"] = false;

            Dictionary<string, object> miniSnap = null;
            try
            {
                miniSnap = HandleSnapshot(miniOpts);
            }
            catch
            {
                miniSnap = null;
            }

            bool hasStrong = false;
            List<string> modalBtns = ExtractButtonRefsFromSnap(miniSnap, true, out hasStrong, 6);

            Dictionary<string, object> inWinAlert = new Dictionary<string, object>();
            inWinAlert["dialog_hwnd"] = FormatHwnd(targetWindowHwnd);
            if (hasStrong && modalBtns.Count > 0)
            {
                inWinAlert["event"] = "WINDOW_STILL_OPEN_MODAL_DETECTED";
                inWinAlert["modal_kind"] = "in_window_dialog";
                inWinAlert["buttons"] = modalBtns;
                res["hint"] = "ATTENZIONE: la finestra NON si e chiusa (rilevato popup in-window). Controlla post_action_alert.buttons e invoca il ref desiderato con cu_run.";
            }
            else
            {
                inWinAlert["event"] = "WINDOW_STILL_OPEN";
                inWinAlert["modal_kind"] = "none";
                bool unused = false;
                List<string> anyBtns = ExtractButtonRefsFromSnap(miniSnap, false, out unused, 6);
                if (anyBtns.Count > 0)
                {
                    inWinAlert["buttons"] = anyBtns;
                }
                res["hint"] = "ATTENZIONE: la finestra NON si e chiusa (possibile popup di conferma o operazione in corso). Verifica con cu_inspect.";
            }
            res["post_action_alert"] = inWinAlert;
            EnrichCloseVerificationGuards(res, targetWindowHwnd, miniSnap);
        }

        private Dictionary<string, object> InspectWindowPreexistingContent(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd))
            {
                return null;
            }

            string title = NativeMethods.GetWindowTitle(hwnd) ?? "";
            bool hasUnsaved =
                title.StartsWith("*", StringComparison.Ordinal) ||
                title.EndsWith("*", StringComparison.Ordinal) ||
                title.IndexOf(" - Modificato", StringComparison.OrdinalIgnoreCase) >= 0;

            int detectedChars = 0;
            NativeMethods.EnumChildWindows(hwnd, delegate(IntPtr childHwnd, IntPtr lParam)
            {
                if (childHwnd == IntPtr.Zero || !NativeMethods.IsWindowVisible(childHwnd))
                {
                    return true;
                }
                string cls = NativeMethods.GetWindowClass(childHwnd) ?? "";
                if (string.Equals(cls, "Edit", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "RichEditD2DPT", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "RICHEDIT50W", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "RICHEDIT20W", StringComparison.OrdinalIgnoreCase))
                {
                    IntPtr lenPtr = IntPtr.Zero;
                    IntPtr okLen = NativeMethods.SendMessageTimeout(
                        childHwnd,
                        NativeMethods.WM_GETTEXTLENGTH,
                        IntPtr.Zero,
                        IntPtr.Zero,
                        NativeMethods.SMTO_ABORTIFHUNG,
                        50,
                        out lenPtr);
                    if (okLen != IntPtr.Zero)
                    {
                        long len64 = lenPtr.ToInt64();
                        int len = len64 > int.MaxValue ? int.MaxValue : (len64 < 0 ? 0 : (int)len64);
                        if (len > detectedChars)
                        {
                            detectedChars = len;
                        }
                    }
                }
                return true;
            }, IntPtr.Zero);

            if (!hasUnsaved && detectedChars <= 0)
            {
                return null;
            }

            Dictionary<string, object> info = new Dictionary<string, object>();
            info["has_preexisting_content"] = true;
            if (hasUnsaved)
            {
                info["has_unsaved_changes"] = true;
            }
            if (detectedChars > 0)
            {
                info["detected_chars"] = detectedChars;
            }
            info["note"] = "Finestra aperta/riusata con contenuto gia presente: usa Ctrl+A prima di scrivere se vuoi sostituirlo.";
            return info;
        }

        internal static bool ShouldAutoTreatPointAsScreen(NativeMethods.RECT winRect, int px, int py)
        {
            int winW = Math.Max(1, winRect.Right - winRect.Left);
            int winH = Math.Max(1, winRect.Bottom - winRect.Top);
            bool outsideRelBounds = (px < 0 || px > winW || py < 0 || py > winH);
            if (!outsideRelBounds)
            {
                return false;
            }
            return px >= winRect.Left && px <= winRect.Right && py >= winRect.Top && py <= winRect.Bottom;
        }

        internal static bool ShouldAutoTreatPairAsScreen(NativeMethods.RECT winRect, int x1, int y1, int x2, int y2)
        {
            return ShouldAutoTreatPointAsScreen(winRect, x1, y1) || ShouldAutoTreatPointAsScreen(winRect, x2, y2);
        }
    }
}
