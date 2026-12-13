// ============================================================================
// Module 8/9: Sensors/WatchEngine.cs
// Zero-Focus Reactive Watcher & Trigger (cu_watch, cu_read_fast, cu_watch_react)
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
        // ====================================================================
        // 9B. cu_watch / cu_read_fast / cu_watch_react (Zero-Focus Watch & Reactive Trigger)
        // ====================================================================
        private static readonly Regex NumericTokenRegex = new Regex(
            @"[-+]?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d+)?",
            RegexOptions.Compiled);

        private static string StripInvisibleDirectionChars(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            StringBuilder sb = new StringBuilder(s.Length);
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if (c == '\u200E' || c == '\u200F' ||
                    (c >= '\u202A' && c <= '\u202E') ||
                    (c >= '\u2066' && c <= '\u2069') ||
                    c == '\uFEFF')
                {
                    continue;
                }
                if (c == '\u2212' || c == '\u2013' || c == '\u2014')
                {
                    sb.Append('-');
                }
                else if (c == '\u00A0' || c == '\u202F')
                {
                    sb.Append(' ');
                }
                else
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        public static bool TryExtractNumericValue(string raw, out double value)
        {
            value = 0.0;
            if (string.IsNullOrWhiteSpace(raw)) return false;

            string cleaned = StripInvisibleDirectionChars(raw).Trim();
            if (cleaned.Length == 0) return false;

            MatchCollection matches = NumericTokenRegex.Matches(cleaned);
            if (matches == null || matches.Count == 0) return false;

            string token = matches[matches.Count - 1].Value;
            if (string.IsNullOrEmpty(token)) return false;

            bool isNegative = false;
            if (token.StartsWith("-", StringComparison.Ordinal))
            {
                isNegative = true;
                token = token.Substring(1);
            }
            else if (token.StartsWith("+", StringComparison.Ordinal))
            {
                token = token.Substring(1);
            }

            int lastDot = token.LastIndexOf('.');
            int lastComma = token.LastIndexOf(',');
            string normalized;

            if (lastDot >= 0 && lastComma >= 0)
            {
                if (lastComma > lastDot)
                {
                    normalized = token.Replace(".", "").Replace(',', '.');
                }
                else
                {
                    normalized = token.Replace(",", "");
                }
            }
            else if (lastComma >= 0)
            {
                string[] parts = token.Split(',');
                if (parts.Length > 2)
                {
                    normalized = token.Replace(",", "");
                }
                else
                {
                    bool englishContext = cleaned.IndexOf("Display is", StringComparison.OrdinalIgnoreCase) >= 0;
                    if (englishContext && parts.Length == 2 && parts[1].Length == 3 && parts[0].Length >= 1 && parts[0].Length <= 3 && parts[0] != "0")
                    {
                        normalized = parts[0] + parts[1];
                    }
                    else
                    {
                        normalized = token.Replace(',', '.');
                    }
                }
            }
            else if (lastDot >= 0)
            {
                string[] parts = token.Split('.');
                if (parts.Length > 2)
                {
                    normalized = token.Replace(".", "");
                }
                else
                {
                    bool italianContext =
                        cleaned.IndexOf("schermo", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        cleaned.IndexOf("Totale", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        cleaned.IndexOf("€", StringComparison.OrdinalIgnoreCase) >= 0;
                    if (italianContext && parts.Length == 2 && parts[1].Length == 3 && parts[0].Length >= 1 && parts[0].Length <= 3 && parts[0] != "0")
                    {
                        normalized = parts[0] + parts[1];
                    }
                    else
                    {
                        normalized = token;
                    }
                }
            }
            else
            {
                normalized = token;
            }

            double parsed;
            if (!double.TryParse(normalized, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed))
            {
                return false;
            }
            value = isNegative ? -parsed : parsed;
            if (Math.Abs(value) < 1e-12) value = 0.0;
            return true;
        }

        private string ReadElementRawTextFast(IntPtr el, IntPtr elHwnd)
        {
            if (el == IntPtr.Zero) return "";
            string val = UiaCom.ValueGetCurrentValue(el);
            if (!string.IsNullOrEmpty(val))
            {
                return val;
            }
            string name = UiaCom.GetElementName(el);
            if (!string.IsNullOrEmpty(name))
            {
                return name;
            }
            if (elHwnd == IntPtr.Zero)
            {
                elHwnd = UiaCom.GetElementNativeHwnd(el);
            }
            if (elHwnd != IntPtr.Zero)
            {
                string wtxt = NativeMethods.GetControlWin32Text(elHwnd);
                if (!string.IsNullOrEmpty(wtxt))
                {
                    return wtxt;
                }
            }
            return "";
        }

        private SnapshotSession EnsureInteractiveSessionForWindow(IntPtr windowHwnd)
        {
            if (windowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(windowHwnd))
            {
                return null;
            }
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                SnapshotSession s = _snapshots[i];
                if (s.WindowHwnd == windowHwnd && s.Entries.Count > 3)
                {
                    return s;
                }
            }
            Dictionary<string, object> snapParams = new Dictionary<string, object>();
            snapParams["hwnd"] = FormatHwnd(windowHwnd);
            snapParams["only_interactive"] = true;
            snapParams["compact"] = true;
            try
            {
                HandleSnapshot(snapParams);
            }
            catch
            {
            }
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                if (_snapshots[i].WindowHwnd == windowHwnd)
                {
                    return _snapshots[i];
                }
            }
            return null;
        }

        private bool ResolveWatchTarget(
            Dictionary<string, object> p,
            out IntPtr targetWindowHwnd,
            out IntPtr targetEl,
            out IntPtr targetNativeHwnd,
            out string resolvedRefId,
            out bool releaseEl)
        {
            targetWindowHwnd = IntPtr.Zero;
            targetEl = IntPtr.Zero;
            targetNativeHwnd = IntPtr.Zero;
            resolvedRefId = "";
            releaseEl = false;

            string refId = GetStepOrReqRefId(p);
            IntPtr explicitHwnd = ResolveWindowHwnd(p);
            CachedElementEntry cached = null;

            if (refId.Length > 0 && TryResolveRefEntry(refId, explicitHwnd, out cached) && cached != null && cached.ElementPtr != IntPtr.Zero)
            {
                targetWindowHwnd = cached.WindowHwnd;
                targetEl = cached.ElementPtr;
                targetNativeHwnd = cached.NativeHwnd;
                resolvedRefId = cached.RefId;
                return true;
            }

            targetWindowHwnd = explicitHwnd;
            if (targetWindowHwnd == IntPtr.Zero && refId.Length > 0)
            {
                targetWindowHwnd = ResolveHwndFromRefId(refId);
            }
            if (targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
            {
                EnsureWindowUnminimized(targetWindowHwnd, p);
                if (refId.Length > 0)
                {
                    EnsureInteractiveSessionForWindow(targetWindowHwnd);
                    if (TryResolveRefEntry(refId, targetWindowHwnd, out cached) && cached != null && cached.ElementPtr != IntPtr.Zero)
                    {
                        targetEl = cached.ElementPtr;
                        targetNativeHwnd = cached.NativeHwnd;
                        resolvedRefId = cached.RefId;
                        return true;
                    }
                }

                string wantAutoId = GetStringParam(p, "automation_id", "").Trim();
                string wantName = GetStringParam(p, "name", "").Trim();
                string wantType = GetStringParam(p, "control_type", "").Trim();
                string wantContains = GetStringParam(p, "contains", "").Trim();
                bool hasSelectors = wantAutoId.Length > 0 || wantName.Length > 0 || wantType.Length > 0 || wantContains.Length > 0;

                if (hasSelectors)
                {
                    SnapshotSession sess = null;
                    for (int i = _snapshots.Count - 1; i >= 0; i--)
                    {
                        if (_snapshots[i].WindowHwnd == targetWindowHwnd)
                        {
                            sess = _snapshots[i];
                            break;
                        }
                    }
                    if (sess != null)
                    {
                        for (int i = 0; i < sess.Entries.Count; i++)
                        {
                            CachedElementEntry ce = sess.Entries[i];
                            if (ce == null || ce.ElementPtr == IntPtr.Zero) continue;
                            if (wantAutoId.Length > 0 && !string.Equals(ce.AutomationId, wantAutoId, StringComparison.OrdinalIgnoreCase)) continue;
                            if (wantType.Length > 0 && !string.Equals(ce.Role, wantType, StringComparison.OrdinalIgnoreCase)) continue;
                            if (wantName.Length > 0 && !string.Equals(ce.Name, wantName, StringComparison.OrdinalIgnoreCase) &&
                                (ce.Name == null || ce.Name.IndexOf(wantName, StringComparison.OrdinalIgnoreCase) < 0)) continue;
                            if (wantContains.Length > 0)
                            {
                                bool hit = (ce.Name != null && ce.Name.IndexOf(wantContains, StringComparison.OrdinalIgnoreCase) >= 0) ||
                                           (ce.AutomationId != null && ce.AutomationId.IndexOf(wantContains, StringComparison.OrdinalIgnoreCase) >= 0);
                                if (!hit) continue;
                            }
                            targetEl = ce.ElementPtr;
                            targetNativeHwnd = ce.NativeHwnd;
                            resolvedRefId = ce.RefId;
                            return true;
                        }
                    }

                    IntPtr found = FindSingleElementBySelectors(targetWindowHwnd, p);
                    if (found != IntPtr.Zero)
                    {
                        targetEl = found;
                        targetNativeHwnd = UiaCom.GetElementNativeHwnd(found);
                        resolvedRefId = refId;
                        releaseEl = true;
                        return true;
                    }
                    return false;
                }

                // Default primary Text/Edit/Document element when only window is provided
                SnapshotSession autoSess = EnsureInteractiveSessionForWindow(targetWindowHwnd);
                if (autoSess != null)
                {
                    for (int i = 0; i < autoSess.Entries.Count; i++)
                    {
                        CachedElementEntry ce = autoSess.Entries[i];
                        if (ce != null && ce.ElementPtr != IntPtr.Zero &&
                            (ce.Role == "Edit" || ce.Role == "Document" || ce.Role == "Text"))
                        {
                            targetEl = ce.ElementPtr;
                            targetNativeHwnd = ce.NativeHwnd;
                            resolvedRefId = ce.RefId;
                            return true;
                        }
                    }
                }
            }

            return false;
        }

        private Dictionary<string, object> HandleReadFast(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            IntPtr fgBefore = NativeMethods.GetForegroundWindow();
            string condition = GetStringParam(p, "condition", GetStringParam(p, "until", "")).Trim().ToLowerInvariant();
            bool isExistenceCheck = (condition == "appears" || condition == "disappears");

            IntPtr targetWindowHwnd = IntPtr.Zero;
            IntPtr targetEl = IntPtr.Zero;
            IntPtr targetNativeHwnd = IntPtr.Zero;
            string resolvedRefId = "";
            bool releaseEl = false;

            try
            {
                if (isExistenceCheck)
                {
                    targetWindowHwnd = ResolveWindowHwnd(p);
                    string refId = GetStepOrReqRefId(p);
                    if (targetWindowHwnd == IntPtr.Zero && refId.Length > 0)
                    {
                        targetWindowHwnd = ResolveHwndFromRefId(refId);
                    }
                    IntPtr found = IntPtr.Zero;
                    if (targetWindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetWindowHwnd))
                    {
                        found = FindSingleElementBySelectors(targetWindowHwnd, p);
                    }
                    bool exists = found != IntPtr.Zero;
                    string rawText = "";
                    if (found != IntPtr.Zero)
                    {
                        rawText = ReadElementRawTextFast(found, IntPtr.Zero);
                        UiaCom.SafeRelease(ref found);
                    }
                    sw.Stop();
                    Dictionary<string, object> exRes = new Dictionary<string, object>();
                    exRes["ok"] = true;
                    exRes["exists"] = exists;
                    exRes["value_raw"] = rawText;
                    double exNum;
                    if (TryExtractNumericValue(rawText, out exNum))
                    {
                        exRes["value_numeric"] = exNum;
                    }
                    else
                    {
                        exRes["value_numeric"] = null;
                    }
                    if (targetWindowHwnd != IntPtr.Zero) exRes["hwnd"] = FormatHwnd(targetWindowHwnd);
                    exRes["duration_ms"] = sw.ElapsedMilliseconds;
                    IntPtr fgAfterEx = NativeMethods.GetForegroundWindow();
                    exRes["focus_stolen"] = (fgBefore != IntPtr.Zero && fgAfterEx != IntPtr.Zero && fgBefore != fgAfterEx);
                    return exRes;
                }

                bool okResolve = ResolveWatchTarget(p, out targetWindowHwnd, out targetEl, out targetNativeHwnd, out resolvedRefId, out releaseEl);
                if (!okResolve || targetEl == IntPtr.Zero)
                {
                    sw.Stop();
                    Dictionary<string, object> missRes = new Dictionary<string, object>();
                    missRes["ok"] = false;
                    missRes["exists"] = false;
                    missRes["value_raw"] = "";
                    missRes["value_numeric"] = null;
                    if (targetWindowHwnd != IntPtr.Zero) missRes["hwnd"] = FormatHwnd(targetWindowHwnd);
                    missRes["error"] = "Target element could not be resolved for cu_read_fast.";
                    missRes["duration_ms"] = sw.ElapsedMilliseconds;
                    missRes["focus_stolen"] = false;
                    return missRes;
                }

                string raw = ReadElementRawTextFast(targetEl, targetNativeHwnd);
                double numVal;
                bool hasNum = TryExtractNumericValue(raw, out numVal);

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["exists"] = true;
                if (targetWindowHwnd != IntPtr.Zero) res["hwnd"] = FormatHwnd(targetWindowHwnd);
                if (!string.IsNullOrEmpty(resolvedRefId)) res["ref_id"] = resolvedRefId;
                res["value_raw"] = raw ?? "";
                if (hasNum)
                {
                    res["value_numeric"] = numVal;
                }
                else
                {
                    res["value_numeric"] = null;
                }
                res["duration_ms"] = sw.ElapsedMilliseconds;
                IntPtr fgAfter = NativeMethods.GetForegroundWindow();
                res["focus_stolen"] = (fgBefore != IntPtr.Zero && fgAfter != IntPtr.Zero && fgBefore != fgAfter);
                return res;
            }
            finally
            {
                if (releaseEl && targetEl != IntPtr.Zero)
                {
                    UiaCom.SafeRelease(ref targetEl);
                }
            }
        }

        private Dictionary<string, object> HandleWatchReact(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();
            IntPtr fgBefore = NativeMethods.GetForegroundWindow();

            IntPtr targetWindowHwnd = IntPtr.Zero;
            IntPtr targetEl = IntPtr.Zero;
            IntPtr targetNativeHwnd = IntPtr.Zero;
            string resolvedRefId = "";
            bool releaseEl = false;

            try
            {
                ResolveWatchTarget(p, out targetWindowHwnd, out targetEl, out targetNativeHwnd, out resolvedRefId, out releaseEl);

                ArrayList thenBatchRaw = null;
                if (p != null && p.ContainsKey("then_batch") && p["then_batch"] is ArrayList)
                {
                    thenBatchRaw = (ArrayList)p["then_batch"];
                }
                if (thenBatchRaw == null || thenBatchRaw.Count == 0)
                {
                    throw new ArgumentException("cu_watch_react requires a non-empty 'then_batch' array.");
                }

                Dictionary<string, object> batchPayload = new Dictionary<string, object>();
                if (targetWindowHwnd != IntPtr.Zero) batchPayload["hwnd"] = FormatHwnd(targetWindowHwnd);
                if (!string.IsNullOrEmpty(resolvedRefId)) batchPayload["ref_id"] = resolvedRefId;
                batchPayload["steps"] = thenBatchRaw;
                Dictionary<string, object> batchOut = HandleBatch(batchPayload);

                string afterRaw = targetEl != IntPtr.Zero ? ReadElementRawTextFast(targetEl, targetNativeHwnd) : "";
                double afterNum;
                bool hasAfterNum = TryExtractNumericValue(afterRaw, out afterNum);

                sw.Stop();
                Dictionary<string, object> bRes = new Dictionary<string, object>();
                bRes["ok"] = batchOut.ContainsKey("ok") && batchOut["ok"] is bool && (bool)batchOut["ok"];
                if (targetWindowHwnd != IntPtr.Zero) bRes["hwnd"] = FormatHwnd(targetWindowHwnd);
                if (!string.IsNullOrEmpty(resolvedRefId)) bRes["ref_id"] = resolvedRefId;
                bRes["batch_result"] = batchOut;
                bRes["value_restored"] = afterRaw;
                bRes["value_numeric_restored"] = hasAfterNum ? (object)afterNum : null;
                bRes["reaction_ms"] = sw.ElapsedMilliseconds;
                IntPtr fgAfterB = NativeMethods.GetForegroundWindow();
                bRes["focus_stolen"] = (fgBefore != IntPtr.Zero && fgAfterB != IntPtr.Zero && fgBefore != fgAfterB);
                return bRes;
            }
            finally
            {
                if (releaseEl && targetEl != IntPtr.Zero)
                {
                    UiaCom.SafeRelease(ref targetEl);
                }
            }
        }

        private static bool EvaluateWatchCondition(
            string condition,
            string currentRaw,
            bool hasCurrentNum,
            double currentNum,
            bool currentExists,
            string baselineRaw,
            bool hasBaselineNum,
            double baselineNum,
            string expectedStr,
            bool hasExpectedNum,
            double expectedNum,
            Regex compiledRegex)
        {
            string cur = (currentRaw ?? "").Trim();
            string baseStr = (baselineRaw ?? "").Trim();
            string exp = (expectedStr ?? "").Trim();

            switch (condition)
            {
                case "appears":
                    return currentExists;
                case "disappears":
                    return !currentExists;
                case "equals":
                case "eq":
                    if (hasExpectedNum && hasCurrentNum && Math.Abs(currentNum - expectedNum) <= 1e-6)
                    {
                        return true;
                    }
                    return string.Equals(cur, exp, StringComparison.OrdinalIgnoreCase);
                case "not_equals":
                case "neq":
                case "ne":
                    if (hasExpectedNum)
                    {
                        if (hasCurrentNum)
                        {
                            return Math.Abs(currentNum - expectedNum) > 1e-6;
                        }
                        return !string.Equals(cur, exp, StringComparison.OrdinalIgnoreCase);
                    }
                    return !string.Equals(cur, exp, StringComparison.OrdinalIgnoreCase);
                case "contains":
                    return exp.Length > 0 && cur.IndexOf(exp, StringComparison.OrdinalIgnoreCase) >= 0;
                case "not_contains":
                    return exp.Length == 0 || cur.IndexOf(exp, StringComparison.OrdinalIgnoreCase) < 0;
                case "regex":
                case "matches":
                    return compiledRegex != null && compiledRegex.IsMatch(cur);
                case "changed":
                default:
                    if (hasBaselineNum && hasCurrentNum)
                    {
                        if (Math.Abs(currentNum - baselineNum) > 1e-6) return true;
                    }
                    return !string.Equals(cur, baseStr, StringComparison.Ordinal);
            }
        }

        private Dictionary<string, object> HandleWatch(Dictionary<string, object> p)
        {
            Stopwatch totalSw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            string rawCond = GetStringParam(p, "condition", GetStringParam(p, "until", "")).Trim().ToLowerInvariant();
            if (rawCond.Length == 0)
            {
                rawCond = "changed";
            }

            string expectedStr = "";
            if (p != null && p.ContainsKey("expected") && p["expected"] != null)
            {
                expectedStr = p["expected"].ToString();
            }

            double expectedNum = 0.0;
            bool hasExpectedNum = !string.IsNullOrWhiteSpace(expectedStr) && TryExtractNumericValue(expectedStr, out expectedNum);

            string explicitBaseline = GetStringParam(p, "baseline", "");
            bool hasExplicitBaseline = p != null && p.ContainsKey("baseline") && p["baseline"] != null;
            if (!hasExplicitBaseline && rawCond == "changed" && !string.IsNullOrEmpty(expectedStr))
            {
                explicitBaseline = expectedStr;
                hasExplicitBaseline = true;
            }

            int intervalMs = Math.Max(10, Math.Min(2000, GetIntParam(p, "interval_ms", 40)));
            int defaultSettleMs = (rawCond == "changed" || rawCond == "not_equals" || rawCond == "neq" || rawCond == "ne") ? 150 : 0;
            int settleMs = Math.Max(0, Math.Min(10000, GetIntParam(p, "settle_ms", defaultSettleMs)));
            int timeoutMs = Math.Max(50, Math.Min(300000, GetIntParam(p, "timeout_ms", 30000)));
            int durationMs = Math.Max(0, Math.Min(300000, GetIntParam(p, "duration_ms", 0)));
            int maxTriggers = Math.Max(0, GetIntParam(p, "max_triggers", 0));
            bool snapshotAfter = GetBoolParam(p, "snapshot_after", false);

            Regex compiledRegex = null;
            if (rawCond == "regex" || rawCond == "matches")
            {
                compiledRegex = new Regex(expectedStr, RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
            }

            Dictionary<string, object> firstSample = HandleReadFast(p);
            IntPtr targetWindowHwnd = firstSample.ContainsKey("hwnd") ? ParseHwndValue(firstSample["hwnd"]) : ResolveWindowHwnd(p);
            string resolvedRefId = GetStringParam(firstSample, "ref_id", GetStepOrReqRefId(p));
            FocusTelemetryState before = CaptureTelemetryState(targetWindowHwnd);

            string initialRaw = GetStringParam(firstSample, "value_raw", "");
            double initialNum = 0.0;
            bool hasInitialNum = TryExtractNumericValue(initialRaw, out initialNum);

            string baselineRaw = hasExplicitBaseline ? explicitBaseline : initialRaw;
            double baselineNum = 0.0;
            bool hasBaselineNum = TryExtractNumericValue(baselineRaw, out baselineNum);

            List<Dictionary<string, object>> guardianEvents = new List<Dictionary<string, object>>();
            Dictionary<string, object> lastBatchResult = null;
            int polls = 0;
            bool anyMatched = false;
            bool timedOut = false;
            string finalRaw = initialRaw;
            object finalNumObj = hasInitialNum ? (object)initialNum : null;

            bool isContinuous = durationMs > 0 || maxTriggers > 1;
            long loopBudgetMs = durationMs > 0 ? durationMs : timeoutMs;

            string candidateRaw = null;
            long candidateSinceMs = -1;

            BeginActiveOperation(p);
            try
            {
            while (true)
            {
                if (IsPanicStopRequested())
                {
                    totalSw.Stop();
                    return BuildAbortedResponse("watch", targetWindowHwnd, before, totalSw.ElapsedMilliseconds);
                }
                Dictionary<string, object> sample = (polls == 0) ? firstSample : HandleReadFast(p);
                polls++;

                bool exists = sample.ContainsKey("exists") && sample["exists"] is bool && (bool)sample["exists"];
                string curRaw = GetStringParam(sample, "value_raw", "");
                double curNum = 0.0;
                bool hasCurNum = TryExtractNumericValue(curRaw, out curNum);
                finalRaw = curRaw;
                finalNumObj = hasCurNum ? (object)curNum : null;

                bool condMet = EvaluateWatchCondition(
                    rawCond,
                    curRaw,
                    hasCurNum,
                    curNum,
                    exists,
                    baselineRaw,
                    hasBaselineNum,
                    baselineNum,
                    expectedStr,
                    hasExpectedNum,
                    expectedNum,
                    compiledRegex);

                long nowMs = totalSw.ElapsedMilliseconds;
                if (condMet)
                {
                    if (candidateRaw == null || !string.Equals(candidateRaw, curRaw, StringComparison.Ordinal))
                    {
                        candidateRaw = curRaw;
                        candidateSinceMs = nowMs;
                    }

                    if ((nowMs - candidateSinceMs) >= settleMs)
                    {
                        anyMatched = true;
                        bool hasReaction = p != null && p.ContainsKey("then_batch") && p["then_batch"] != null;
                        if (hasReaction)
                        {
                            Dictionary<string, object> reactParams = new Dictionary<string, object>(p);
                            if (targetWindowHwnd != IntPtr.Zero) reactParams["hwnd"] = FormatHwnd(targetWindowHwnd);
                            if (!string.IsNullOrEmpty(resolvedRefId)) reactParams["ref_id"] = resolvedRefId;

                            Dictionary<string, object> reactOut = HandleWatchReact(reactParams);
                            if (reactOut.ContainsKey("batch_result"))
                            {
                                lastBatchResult = reactOut["batch_result"] as Dictionary<string, object>;
                            }
                            string restRaw = GetStringParam(reactOut, "value_restored", curRaw);
                            object restNumObj = reactOut.ContainsKey("value_numeric_restored") ? reactOut["value_numeric_restored"] : finalNumObj;
                            finalRaw = restRaw;
                            finalNumObj = restNumObj;

                            Dictionary<string, object> ev = new Dictionary<string, object>();
                            ev["timestamp"] = DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture);
                            ev["elapsed_ms"] = totalSw.ElapsedMilliseconds;
                            ev["value_detected"] = curRaw;
                            ev["value_numeric_detected"] = hasCurNum ? (object)curNum : null;
                            ev["value_restored"] = restRaw;
                            ev["value_numeric_restored"] = restNumObj;
                            ev["reaction_ms"] = reactOut.ContainsKey("reaction_ms") ? reactOut["reaction_ms"] : 0;
                            ev["focus_stolen"] = reactOut.ContainsKey("focus_stolen") ? reactOut["focus_stolen"] : false;
                            guardianEvents.Add(ev);

                            baselineRaw = restRaw;
                            hasBaselineNum = TryExtractNumericValue(baselineRaw, out baselineNum);
                            candidateRaw = null;
                            candidateSinceMs = -1;
                        }
                        else
                        {
                            Dictionary<string, object> ev = new Dictionary<string, object>();
                            ev["timestamp"] = DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture);
                            ev["elapsed_ms"] = totalSw.ElapsedMilliseconds;
                            ev["value_detected"] = curRaw;
                            ev["value_numeric_detected"] = hasCurNum ? (object)curNum : null;
                            ev["focus_stolen"] = false;
                            guardianEvents.Add(ev);

                            baselineRaw = curRaw;
                            hasBaselineNum = TryExtractNumericValue(baselineRaw, out baselineNum);
                            candidateRaw = null;
                            candidateSinceMs = -1;
                        }

                        if (!isContinuous)
                        {
                            break;
                        }
                        if (maxTriggers > 0 && guardianEvents.Count >= maxTriggers)
                        {
                            break;
                        }
                    }
                }
                else
                {
                    candidateRaw = null;
                    candidateSinceMs = -1;
                }

                if (totalSw.ElapsedMilliseconds >= loopBudgetMs)
                {
                    if (!isContinuous && !anyMatched)
                    {
                        timedOut = true;
                    }
                    break;
                }

                Thread.Sleep(intervalMs);
            }

            Dictionary<string, object> snapAfterRes = null;
            if (snapshotAfter && targetWindowHwnd != IntPtr.Zero)
            {
                snapAfterRes = BuildSnapshotAfterResult(p, targetWindowHwnd, resolvedRefId);
            }

            totalSw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["action"] = "watch";
            res["matched"] = anyMatched;
            res["timed_out"] = timedOut;
            res["condition"] = rawCond;
            if (targetWindowHwnd != IntPtr.Zero) res["hwnd"] = FormatHwnd(targetWindowHwnd);
            if (!string.IsNullOrEmpty(resolvedRefId)) res["ref_id"] = resolvedRefId;
            res["value_before"] = initialRaw;
            res["value_after"] = finalRaw;
            res["value_numeric"] = finalNumObj;
            res["polls"] = polls;
            res["elapsed_ms"] = totalSw.ElapsedMilliseconds;
            res["interval_ms"] = intervalMs;
            res["settle_ms"] = settleMs;
            if (durationMs > 0)
            {
                res["duration_ms_configured"] = durationMs;
            }
            if (maxTriggers > 0)
            {
                res["max_triggers"] = maxTriggers;
            }
            if (guardianEvents.Count > 0 || durationMs > 0 || maxTriggers > 0)
            {
                res["events_count"] = guardianEvents.Count;
                res["events"] = guardianEvents;
            }
            if (lastBatchResult != null)
            {
                res["batch_result"] = lastBatchResult;
            }
            if (snapAfterRes != null)
            {
                res["snapshot_after"] = snapAfterRes;
            }

            AttachAntiHallucinationTelemetry(res, "UIA_ZeroFocusWatch", totalSw.ElapsedMilliseconds, targetWindowHwnd, before);
            return res;
            }
            finally
            {
                EndActiveOperation();
            }
        }
    }
}
