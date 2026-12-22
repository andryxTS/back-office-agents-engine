// ============================================================================
// Module 5/9: Snapshot/SnapshotWalker.cs
// UIA TreeWalker, Semantic RefId Attribution, Find, Grid, OCR, Screenshot & Observe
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
    internal sealed class SnapshotOptions
    {
        public bool Diff;
        public int MaxBytes;
        public int MaxNodes;
        public int MaxDepth;
        public bool HasExplicitMaxDepth;
        public bool IncludePatterns;
        public bool Compact;
        public bool InteractiveOnly;
        public bool HasExplicitInteractiveOnly;
        public bool LegacyOnlyInteractive;
        public string FilterText;
        public List<string> FilterTextTerms;
        public bool HasRegion;
        public int RegionX;
        public int RegionY;
        public int RegionW;
        public int RegionH;
        public HashSet<string> FilterTypes;
        public string ShellTarget;

        public bool HasActiveFilter
        {
            get
            {
                return (FilterTextTerms != null && FilterTextTerms.Count > 0) ||
                       HasRegion ||
                       InteractiveOnly ||
                       (FilterTypes != null && FilterTypes.Count > 0);
            }
        }

        public SnapshotOptions()
        {
            Diff = false;
            MaxBytes = 12288;
            MaxNodes = 150;
            MaxDepth = 8;
            HasExplicitMaxDepth = false;
            IncludePatterns = true;
            Compact = false;
            InteractiveOnly = false;
            HasExplicitInteractiveOnly = false;
            LegacyOnlyInteractive = false;
            FilterText = "";
            FilterTextTerms = new List<string>();
            HasRegion = false;
            RegionX = 0;
            RegionY = 0;
            RegionW = 0;
            RegionH = 0;
            FilterTypes = null;
            ShellTarget = "";
        }
    }

    internal sealed partial class WorkerEngine
    {
        internal const long InlineBase64ThresholdBytes = 7500L;
        private const int MAX_BASELINE_LRU = 16;
        private const int DEFAULT_SNAPSHOT_MAX_BYTES = 12288;
        private const int MIN_SNAPSHOT_MAX_BYTES = 2048;
        private const int MAX_SNAPSHOT_MAX_BYTES = 32768;
        private const int DEFAULT_SNAPSHOT_MAX_NODES = 150;
        private const int MIN_SNAPSHOT_MAX_NODES = 20;
        private const int MAX_SNAPSHOT_MAX_NODES = 400;
        private const int UIA_CT_LIST_ITEM = 50007;
        private const int UIA_CT_TEXT = 50020;
        private const int UIA_CT_TREE_ITEM = 50024;
        private const int UIA_CT_DATA_ITEM = 50029;
        private const int ITEM_TEXT_AGG_MAX_DEPTH = 3;
        private const int ITEM_TEXT_AGG_MAX_NODES = 16;
        private const int ITEM_TEXT_AGG_MAX_PARTS = 8;
        private const int ITEM_TEXT_AGG_MAX_CHARS = 140;

        private readonly List<SnapshotBaseline> _snapshotBaselines = new List<SnapshotBaseline>();
        private const int MAX_VISUAL_STAMPS_LRU = 16;
        private int _nextCaptureId = 1;
        private readonly List<WindowVisualStamp> _visualStamps = new List<WindowVisualStamp>();

        private sealed class WindowVisualStamp
        {
            public string CaptureId;
            public IntPtr Hwnd;
            public NativeMethods.RECT Bounds;
            public int Width;
            public int Height;
            public DateTime CapturedUtc;
        }

        internal string RecordVisualStamp(IntPtr hwnd, NativeMethods.RECT bounds)
        {
            string capId = "cap_" + (_nextCaptureId++).ToString(CultureInfo.InvariantCulture);
            if (hwnd == IntPtr.Zero) return capId;

            for (int i = _visualStamps.Count - 1; i >= 0; i--)
            {
                if (_visualStamps[i].Hwnd == hwnd)
                {
                    _visualStamps.RemoveAt(i);
                }
            }

            WindowVisualStamp st = new WindowVisualStamp();
            st.CaptureId = capId;
            st.Hwnd = hwnd;
            st.Bounds = bounds;
            st.Width = Math.Max(0, bounds.Right - bounds.Left);
            st.Height = Math.Max(0, bounds.Bottom - bounds.Top);
            st.CapturedUtc = DateTime.UtcNow;

            while (_visualStamps.Count >= MAX_VISUAL_STAMPS_LRU)
            {
                _visualStamps.RemoveAt(0);
            }
            _visualStamps.Add(st);
            return capId;
        }

        private bool TryGetVisualStamp(IntPtr hwnd, out WindowVisualStamp stamp)
        {
            stamp = null;
            if (hwnd == IntPtr.Zero || _visualStamps.Count == 0) return false;
            for (int i = _visualStamps.Count - 1; i >= 0; i--)
            {
                if (_visualStamps[i].Hwnd == hwnd)
                {
                    stamp = _visualStamps[i];
                    return true;
                }
            }
            return false;
        }

        internal bool CheckVisualCoordinateStaleness(
            IntPtr targetHwnd,
            Dictionary<string, object> p,
            bool isScreenCoords,
            out Dictionary<string, object> staleError)
        {
            staleError = null;
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd)) return false;
            if (GetBoolParam(p, "ignore_stale_bounds", false)) return false;

            WindowVisualStamp stamp;
            if (!TryGetVisualStamp(targetHwnd, out stamp) || stamp == null) return false;
            if ((DateTime.UtcNow - stamp.CapturedUtc).TotalMinutes > 5.0) return false;

            string reqCapId = GetStringParam(p, "capture_id", "").Trim();
            bool capIdMismatch = reqCapId.Length > 0 && !string.Equals(reqCapId, stamp.CaptureId, StringComparison.OrdinalIgnoreCase);

            NativeMethods.RECT curRc;
            if (!NativeMethods.GetWindowRect(targetHwnd, out curRc)) return false;
            int curW = Math.Max(0, curRc.Right - curRc.Left);
            int curH = Math.Max(0, curRc.Bottom - curRc.Top);

            bool resized = Math.Abs(curW - stamp.Width) > 20 || Math.Abs(curH - stamp.Height) > 20;
            bool movedForScreen = isScreenCoords &&
                (Math.Abs(curRc.Left - stamp.Bounds.Left) > 20 || Math.Abs(curRc.Top - stamp.Bounds.Top) > 20);

            if (!capIdMismatch && !resized && !movedForScreen)
            {
                return false;
            }

            string reasonDetail = capIdMismatch
                ? ("capture_id '" + reqCapId + "' is stale (latest is '" + stamp.CaptureId + "')")
                : string.Format(
                    CultureInfo.InvariantCulture,
                    "window bounds changed since {0} ({1}x{2}@{3},{4} -> {5}x{6}@{7},{8})",
                    stamp.CaptureId,
                    stamp.Width, stamp.Height, stamp.Bounds.Left, stamp.Bounds.Top,
                    curW, curH, curRc.Left, curRc.Top);

            staleError = new Dictionary<string, object>();
            staleError["ok"] = false;
            staleError["error_code"] = "STALE_COORDINATES";
            staleError["error"] = "Coordinate click aborted: " + reasonDetail + ".";
            staleError["recovery_hint"] = "Richiama cu_screenshot per aggiornare le coordinate, oppure passa ignore_stale_bounds:true se intenzionale.";
            staleError["expected_capture_id"] = stamp.CaptureId;
            staleError["previous_bounds"] = BuildBoundsDict(stamp.Bounds);
            staleError["current_bounds"] = BuildBoundsDict(curRc);
            staleError["hwnd"] = FormatHwnd(targetHwnd);
            staleError["method_used"] = "AntiStale_CoordinateGuard";
            staleError["focus_stolen"] = false;
            return true;
        }

        private static readonly HashSet<string> InteractiveRoleNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Button",
            "Edit",
            "ComboBox",
            "CheckBox",
            "RadioButton",
            "MenuItem",
            "TabItem",
            "ListItem",
            "Hyperlink",
            "TreeItem",
            "DataItem",
            "Slider",
            "ToggleButton",
            "SplitButton"
        };

        private sealed class CollectedSnapshotNode
        {
            public IntPtr ElementPtr;
            public IntPtr NativeHwnd;
            public string StructKey;
            public string Role;
            public string Name;
            public string AutoId;
            public string ClassName;
            public NativeMethods.RECT Bounds;
            public int RelLeft;
            public int RelTop;
            public int Width;
            public int Height;
            public List<string> Patterns;
            public bool IsEnabled;
            public bool IsOffscreen;
            public string CurrentValue;
            public string ContextHint;
            public string ActString;
            public bool IsInteractiveStrict;
            public bool IsInteractiveLegacy;
            public bool SkipWhenInteractiveStrict;
            public bool SkipWhenInteractiveLegacy;
            public bool IsPriorityInteractive;
            public string RefId;
        }

        private sealed class SnapshotBaselineNode
        {
            public string RefId;
            public string StructKey;
            public string Role;
            public string Name;
            public string AutoId;
            public int RelLeft;
            public int RelTop;
            public int Width;
            public int Height;
            public string ActString;
            public string CurrentValue;
            public bool IsEnabled;
            public bool IsOffscreen;
            public bool IsPriorityInteractive;
        }

        private sealed class SnapshotBaseline
        {
            public string CanonicalKey;
            public IntPtr WindowHwnd;
            public string ShellTarget;
            public int SnapshotId;
            public DateTime UpdatedUtc;
            public List<SnapshotBaselineNode> Nodes;
            public Dictionary<string, SnapshotBaselineNode> ByStructKey;
        }

        private sealed class SnapshotOutputCandidate
        {
            public string Line;
            public int ByteCost;
            public bool IsPriorityInteractive;
        }
        // ====================================================================
        // 1. cu_list_windows / bg_list_windows
        // ====================================================================
        private Dictionary<string, object> HandleListWindows(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            string filterProc = GetStringParam(p, "filter_process", GetStringParam(p, "process", GetStringParam(p, "process_name", ""))).Trim();
            string filterTitle = GetStringParam(p, "filter_title", GetStringParam(p, "title", GetStringParam(p, "title_contains", ""))).Trim();
            string filterClass = GetStringParam(p, "filter_class", GetStringParam(p, "class_name", "")).Trim();
            int filterPid = GetIntParam(p, "pid", 0);
            bool includeMinimized = GetBoolParam(p, "include_minimized", true);
            bool includeShell = GetBoolParam(p, "include_shell", false);
            bool excludeHarness = GetExcludeHarnessParam(p, true);
            bool includeOcclusion = GetBoolParam(p, "include_occlusion", false);
            bool includeMonitors = GetBoolParam(p, "include_monitors", false);

            bool hasProcOrPidFilter = filterProc.Length > 0 || filterPid > 0;
            bool hasExplicitIncludeUntitled = p != null && p.ContainsKey("include_untitled") && p["include_untitled"] != null;
            bool includeUntitled = hasExplicitIncludeUntitled
                ? GetBoolParam(p, "include_untitled", false)
                : hasProcOrPidFilter;

            List<Dictionary<string, object>> errors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> monitors = EnumerateMonitors(errors);
            IntPtr fgHwnd = NativeMethods.GetForegroundWindow();
            IntPtr desktopHwnd = includeShell ? FindDesktopWindowHwnd() : IntPtr.Zero;

            List<Dictionary<string, object>> allZWindows = new List<Dictionary<string, object>>();
            int zRank = 0;
            int zIdx = 0;

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd))
                {
                    return true;
                }
                bool isMin = NativeMethods.IsIconic(hWnd);
                if (!isMin && NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }

                string className = NativeMethods.GetWindowClass(hWnd);
                bool isShellSurface =
                    string.Equals(className, "Shell_TrayWnd", StringComparison.Ordinal) ||
                    string.Equals(className, "Shell_SecondaryTrayWnd", StringComparison.Ordinal) ||
                    string.Equals(className, "TopLevelWindowForOverflowXamlIsland", StringComparison.Ordinal) ||
                    string.Equals(className, "NotifyIconOverflowWindow", StringComparison.Ordinal) ||
                    (string.Equals(className, "Progman", StringComparison.Ordinal) && hWnd == desktopHwnd) ||
                    (string.Equals(className, "WorkerW", StringComparison.Ordinal) && hWnd == desktopHwnd);
                bool isPopupMenu = PopupMenuClasses.Contains(className);
                if (ShellExcludedClasses.Contains(className) &&
                    !(includeShell && isShellSurface) &&
                    !(filterClass.Length > 0 && className.IndexOf(filterClass, StringComparison.OrdinalIgnoreCase) >= 0) &&
                    !string.Equals(className, "#32768", StringComparison.Ordinal))
                {
                    return true;
                }

                string title = NativeMethods.GetWindowTitle(hWnd);
                NativeMethods.RECT rc;
                NativeMethods.GetWindowRect(hWnd, out rc);
                int w = rc.Right - rc.Left;
                int h = rc.Bottom - rc.Top;
                if (title.Length == 0)
                {
                    if ((!includeUntitled && !(includeShell && (isShellSurface || isPopupMenu)) && filterClass.Length == 0) || w <= 0 || h <= 0)
                    {
                        return true;
                    }
                }
                else if (!isMin && (w <= 0 || h <= 0))
                {
                    return true;
                }

                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out pid);
                string exePath = NativeMethods.QueryProcessExePath(pid);
                string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
                bool isAntigravity = IsAntigravityProcess(procName, exePath);
                bool isMax = NativeMethods.IsZoomed(hWnd);
                string winState = isMin ? "minimized" : (isMax ? "maximized" : "normal");
                bool isDialog = string.Equals(className, "#32770", StringComparison.Ordinal);
                string category = ClassifyAppCategory(procName, exePath, title, className);
                TrackKnownWindowMetadata(hWnd, className, procName);

                zRank++;

                Dictionary<string, object> item = new Dictionary<string, object>();
                item["hwnd"] = FormatHwnd(hWnd);
                item["pid"] = (int)pid;
                item["process_name"] = procName;
                item["exe_path"] = exePath;
                item["title"] = title;
                item["class_name"] = className;
                item["category"] = category;
                item["is_minimized"] = isMin;
                item["window_state"] = winState;
                item["is_cloaked"] = false;
                item["state"] = winState;
                item["is_foreground"] = (hWnd == fgHwnd);
                item["is_antigravity"] = isAntigravity;
                item["is_dialog"] = isDialog;
                item["is_shell"] = isShellSurface;
                item["z_order_rank"] = zRank;
                item["z_index"] = zIdx++;
                item["monitor_index"] = GetMonitorIndexForWindow(hWnd, monitors);
                item["rect"] = BuildRectDict(rc.Left, rc.Top, rc.Right, rc.Bottom);
                item["bounds"] = BuildBoundsDict(rc);
                allZWindows.Add(item);

                return true;
            });

            if (includeOcclusion)
            {
                List<Dictionary<string, object>> occlusionTargets = new List<Dictionary<string, object>>(allZWindows.Count);
                for (int i = 0; i < allZWindows.Count; i++)
                {
                    Dictionary<string, object> w = allZWindows[i];
                    bool isSh = w.ContainsKey("is_shell") && w["is_shell"] is bool && (bool)w["is_shell"];
                    if (isSh)
                    {
                        bool isCl = w.ContainsKey("is_cloaked") && w["is_cloaked"] is bool && (bool)w["is_cloaked"];
                        string st = w.ContainsKey("state") && w["state"] != null ? w["state"].ToString() : "normal";
                        w["visible_pct"] = (isCl || st == "minimized") ? 0.0 : 100.0;
                        w["occluded_by"] = new List<Dictionary<string, object>>();
                        w["occluded_by_topmost"] = null;
                    }
                    else
                    {
                        occlusionTargets.Add(w);
                    }
                }
                ComputeWindowOcclusions(occlusionTargets);
            }

            List<string> windows = new List<string>();
            for (int i = 0; i < allZWindows.Count; i++)
            {
                Dictionary<string, object> item = allZWindows[i];
                bool isMin = (bool)item["is_minimized"];
                bool isAntigravity = (bool)item["is_antigravity"];
                bool isShellItem = item.ContainsKey("is_shell") && item["is_shell"] is bool && (bool)item["is_shell"];
                int itemPid = (int)item["pid"];
                string procName = item["process_name"].ToString();
                string title = item["title"].ToString();
                string clsName = item.ContainsKey("class_name") && item["class_name"] != null ? item["class_name"].ToString() : "";

                if (!includeMinimized && isMin) continue;
                if (excludeHarness && isAntigravity) continue;
                if (filterPid > 0 && itemPid != filterPid) continue;
                if (filterProc.Length > 0 && procName.IndexOf(filterProc, StringComparison.OrdinalIgnoreCase) < 0) continue;
                if (filterTitle.Length > 0 && title.IndexOf(filterTitle, StringComparison.OrdinalIgnoreCase) < 0) continue;
                if (filterClass.Length > 0 && clsName.IndexOf(filterClass, StringComparison.OrdinalIgnoreCase) < 0) continue;

                Dictionary<string, object> r = (Dictionary<string, object>)item["rect"];
                string rectStr = string.Format(
                    CultureInfo.InvariantCulture,
                    "{0},{1},{2},{3}",
                    (int)r["left"], (int)r["top"], (int)r["width"], (int)r["height"]);

                List<string> flags = new List<string>();
                if ((bool)item["is_foreground"]) flags.Add("fg");
                if (isMin) flags.Add("min");
                if (isAntigravity) flags.Add("ag");
                if ((bool)item["is_dialog"]) flags.Add("dlg");
                if (isShellItem) flags.Add("shell");
                if ((title.Length == 0 || isShellItem) && clsName.Length > 0) flags.Add("cls=" + SanitizePipe(clsName));
                if (includeOcclusion && item.ContainsKey("visible_pct") && item["visible_pct"] != null)
                {
                    double visPct = Convert.ToDouble(item["visible_pct"], CultureInfo.InvariantCulture);
                    flags.Add("vis=" + visPct.ToString("0.#", CultureInfo.InvariantCulture) + "%");
                }
                string flagsStr = string.Join(",", flags.ToArray());

                string line = string.Format(
                    CultureInfo.InvariantCulture,
                    "{0}|{1}|{2}|{3}|{4}|{5}|{6}",
                    item["hwnd"],
                    item["pid"],
                    SanitizePipe(procName),
                    SanitizePipe(title),
                    rectStr,
                    item["z_index"],
                    item["state"]);
                if (flagsStr.Length > 0)
                {
                    line += "|" + flagsStr;
                }
                windows.Add(line);
            }

            sw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["count"] = windows.Count;
            res["duration_ms"] = sw.ElapsedMilliseconds;
            res["dpi_mode"] = _dpiModeLabel;
            res["exclude_harness"] = excludeHarness;
            if (includeUntitled)
            {
                res["include_untitled"] = true;
            }
            if (includeShell)
            {
                res["include_shell"] = true;
            }
            res["auto_set_focus"] = _hasUia2 ? UiaCom.GetAutoSetFocus(_uia2) : -1;
            if (includeMonitors)
            {
                res["monitors"] = CompactMonitorsList(monitors);
            }
            res["schema"] = "hwnd|pid|proc|title|rect|z|state|flags";
            res["windows"] = windows;
            return res;
        }

        internal List<Dictionary<string, object>> GetVisibleTopLevelWindowsByPid(int pid)
        {
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            if (pid <= 0)
            {
                return list;
            }

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd))
                {
                    return true;
                }
                bool isMin = NativeMethods.IsIconic(hWnd);
                if (!isMin && NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }

                uint winPid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out winPid);
                if ((int)winPid != pid)
                {
                    return true;
                }

                string className = NativeMethods.GetWindowClass(hWnd);
                if (ShellPermanentSurfaceClasses.Contains(className) ||
                    string.Equals(className, "IME", StringComparison.Ordinal) ||
                    string.Equals(className, "MSCTFIME UI", StringComparison.Ordinal))
                {
                    return true;
                }

                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc))
                {
                    return true;
                }
                int w = rc.Right - rc.Left;
                int h = rc.Bottom - rc.Top;
                if (w <= 0 || h <= 0)
                {
                    return true;
                }

                string title = NativeMethods.GetWindowTitle(hWnd);
                Dictionary<string, object> rectDict = new Dictionary<string, object>();
                rectDict["x"] = rc.Left;
                rectDict["y"] = rc.Top;
                rectDict["width"] = w;
                rectDict["height"] = h;

                Dictionary<string, object> item = new Dictionary<string, object>();
                item["hwnd"] = FormatHwnd(hWnd);
                item["class_name"] = className;
                item["title"] = title;
                item["rect"] = rectDict;
                list.Add(item);
                return true;
            });

            return list;
        }

        internal List<Dictionary<string, object>> GetVisibleTopLevelWindowsAll(bool includeShellPopups = true)
        {
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            int selfPid = Process.GetCurrentProcess().Id;

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd))
                {
                    return true;
                }
                if (NativeMethods.IsIconic(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }

                string className = NativeMethods.GetWindowClass(hWnd);
                if (ShellPermanentSurfaceClasses.Contains(className) ||
                    string.Equals(className, "IME", StringComparison.Ordinal) ||
                    string.Equals(className, "MSCTFIME UI", StringComparison.Ordinal) ||
                    string.Equals(className, "SysShadow", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(className, "tooltips_class32", StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
                if (!includeShellPopups && ShellTrayPopupClasses.Contains(className))
                {
                    return true;
                }

                uint winPid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out winPid);
                if ((int)winPid == selfPid)
                {
                    return true;
                }
                string procName = GetProcessNameSafe((int)winPid);
                if (string.Equals(procName, "StopOverlay", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(procName, "StopOverlay.exe", StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }

                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc))
                {
                    return true;
                }
                int w = rc.Right - rc.Left;
                int h = rc.Bottom - rc.Top;
                if (w <= 0 || h <= 0)
                {
                    return true;
                }

                string title = NativeMethods.GetWindowTitle(hWnd);
                Dictionary<string, object> rectDict = new Dictionary<string, object>();
                rectDict["x"] = rc.Left;
                rectDict["y"] = rc.Top;
                rectDict["width"] = w;
                rectDict["height"] = h;

                Dictionary<string, object> item = new Dictionary<string, object>();
                item["hwnd"] = FormatHwnd(hWnd);
                item["hwnd_int"] = hWnd.ToInt64();
                item["pid"] = (int)winPid;
                item["process_name"] = procName;
                item["class_name"] = className;
                item["title"] = title;
                item["rect"] = rectDict;
                list.Add(item);
                return true;
            });

            return list;
        }

        internal Dictionary<string, object> BuildPopupSnapshotResult(IntPtr popupHwnd, Dictionary<string, object> p)
        {
            if (popupHwnd == IntPtr.Zero || !NativeMethods.IsWindow(popupHwnd))
            {
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["error"] = "Popup window not found or closed.";
                return errRes;
            }

            Dictionary<string, object> snapOpts = new Dictionary<string, object>();
            if (p != null)
            {
                if (p.ContainsKey("exclude_harness") && p["exclude_harness"] != null) snapOpts["exclude_harness"] = p["exclude_harness"];
                if (p.ContainsKey("exclude_antigravity") && p["exclude_antigravity"] != null) snapOpts["exclude_antigravity"] = p["exclude_antigravity"];
                if (p.ContainsKey("max_depth") && p["max_depth"] != null) snapOpts["max_depth"] = p["max_depth"];
                if (p.ContainsKey("max_nodes") && p["max_nodes"] != null) snapOpts["max_nodes"] = p["max_nodes"];
                if (p.ContainsKey("include_patterns") && p["include_patterns"] != null) snapOpts["include_patterns"] = p["include_patterns"];
            }
            snapOpts["hwnd"] = FormatHwnd(popupHwnd);
            snapOpts["only_interactive"] = true;
            snapOpts["compact"] = true;
            snapOpts["auto_restore_minimized"] = false;

            try
            {
                Dictionary<string, object> res = HandleSnapshot(snapOpts);
                bool resOk = !res.ContainsKey("ok") || !(res["ok"] is bool) || (bool)res["ok"];
                int nodeCount = res.ContainsKey("node_count") && res["node_count"] != null
                    ? Convert.ToInt32(res["node_count"], CultureInfo.InvariantCulture)
                    : 0;
                if (resOk && nodeCount == 0)
                {
                    snapOpts["only_interactive"] = false;
                    res = HandleSnapshot(snapOpts);
                }

                string winClass = NativeMethods.GetWindowClass(popupHwnd);
                string winTitle = NativeMethods.GetWindowTitle(popupHwnd);
                if (!res.ContainsKey("class_name")) res["class_name"] = winClass;
                if (!res.ContainsKey("title")) res["title"] = winTitle;
                return res;
            }
            catch (Exception ex)
            {
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["hwnd"] = FormatHwnd(popupHwnd);
                errRes["class_name"] = NativeMethods.GetWindowClass(popupHwnd);
                errRes["title"] = NativeMethods.GetWindowTitle(popupHwnd);
                errRes["error"] = ex.Message;
                return errRes;
            }
        }

        // ====================================================================
        // 2. cu_snapshot / bg_snapshot (Perception v2: Diff, Hard Cap & Filters)
        // ====================================================================
        private static string ComputeFnv1a64Hex(string input)
        {
            ulong hash = 14695981039346656037UL;
            if (!string.IsNullOrEmpty(input))
            {
                for (int i = 0; i < input.Length; i++)
                {
                    char c = input[i];
                    hash ^= (byte)(c & 0xFF);
                    hash *= 1099511628211UL;
                    hash ^= (byte)((c >> 8) & 0xFF);
                    hash *= 1099511628211UL;
                }
            }
            return hash.ToString("x16", CultureInfo.InvariantCulture);
        }

        private static string BuildSnapshotBaselineKey(IntPtr hwnd, string shellTarget)
        {
            string st = (shellTarget ?? "").Trim().ToLowerInvariant();
            if (st.Length > 0)
            {
                return "shell:" + st;
            }
            return hwnd.ToInt64().ToString(CultureInfo.InvariantCulture);
        }

        private SnapshotBaseline FindSnapshotBaseline(IntPtr hwnd, string shellTarget, bool touchLru)
        {
            if (_snapshotBaselines.Count == 0) return null;
            string canonicalKey = BuildSnapshotBaselineKey(hwnd, shellTarget);
            int foundIdx = -1;

            for (int i = _snapshotBaselines.Count - 1; i >= 0; i--)
            {
                if (string.Equals(_snapshotBaselines[i].CanonicalKey, canonicalKey, StringComparison.OrdinalIgnoreCase))
                {
                    foundIdx = i;
                    break;
                }
            }

            if (foundIdx < 0 && hwnd != IntPtr.Zero)
            {
                string hwndKey = hwnd.ToInt64().ToString(CultureInfo.InvariantCulture);
                for (int i = _snapshotBaselines.Count - 1; i >= 0; i--)
                {
                    SnapshotBaseline b = _snapshotBaselines[i];
                    if (b.WindowHwnd == hwnd || string.Equals(b.CanonicalKey, hwndKey, StringComparison.Ordinal))
                    {
                        foundIdx = i;
                        break;
                    }
                }
            }

            if (foundIdx < 0) return null;

            SnapshotBaseline match = _snapshotBaselines[foundIdx];
            if (touchLru && foundIdx != _snapshotBaselines.Count - 1)
            {
                _snapshotBaselines.RemoveAt(foundIdx);
                _snapshotBaselines.Add(match);
            }
            return match;
        }

        internal bool HasSnapshotBaseline(IntPtr hwnd, string shellTarget)
        {
            return FindSnapshotBaseline(hwnd, shellTarget, false) != null;
        }

        private void StoreSnapshotBaseline(IntPtr hwnd, string shellTarget, int snapshotId, List<CollectedSnapshotNode> allNodes)
        {
            string canonicalKey = BuildSnapshotBaselineKey(hwnd, shellTarget);
            string st = (shellTarget ?? "").Trim().ToLowerInvariant();

            for (int i = _snapshotBaselines.Count - 1; i >= 0; i--)
            {
                SnapshotBaseline existing = _snapshotBaselines[i];
                if (string.Equals(existing.CanonicalKey, canonicalKey, StringComparison.OrdinalIgnoreCase) ||
                    (hwnd != IntPtr.Zero && existing.WindowHwnd == hwnd))
                {
                    _snapshotBaselines.RemoveAt(i);
                }
            }

            List<SnapshotBaselineNode> baseNodes = new List<SnapshotBaselineNode>(allNodes.Count);
            Dictionary<string, SnapshotBaselineNode> byStructKey = new Dictionary<string, SnapshotBaselineNode>(allNodes.Count, StringComparer.Ordinal);
            for (int i = 0; i < allNodes.Count; i++)
            {
                CollectedSnapshotNode src = allNodes[i];
                SnapshotBaselineNode bn = new SnapshotBaselineNode();
                bn.RefId = src.RefId ?? "";
                bn.StructKey = src.StructKey ?? "";
                bn.Role = src.Role ?? "";
                bn.Name = src.Name ?? "";
                bn.AutoId = src.AutoId ?? "";
                bn.RelLeft = src.RelLeft;
                bn.RelTop = src.RelTop;
                bn.Width = src.Width;
                bn.Height = src.Height;
                bn.ActString = src.ActString ?? "";
                bn.CurrentValue = src.CurrentValue ?? "";
                bn.IsEnabled = src.IsEnabled;
                bn.IsOffscreen = src.IsOffscreen;
                bn.IsPriorityInteractive = src.IsPriorityInteractive;
                baseNodes.Add(bn);
                if (!string.IsNullOrEmpty(bn.StructKey) && !byStructKey.ContainsKey(bn.StructKey))
                {
                    byStructKey[bn.StructKey] = bn;
                }
            }

            SnapshotBaseline baseline = new SnapshotBaseline();
            baseline.CanonicalKey = canonicalKey;
            baseline.WindowHwnd = hwnd;
            baseline.ShellTarget = st;
            baseline.SnapshotId = snapshotId;
            baseline.UpdatedUtc = DateTime.UtcNow;
            baseline.Nodes = baseNodes;
            baseline.ByStructKey = byStructKey;

            while (_snapshotBaselines.Count >= MAX_BASELINE_LRU)
            {
                _snapshotBaselines.RemoveAt(0);
            }
            _snapshotBaselines.Add(baseline);
        }

        private static List<string> ParseFilterTextTerms(string rawFilterText)
        {
            List<string> terms = new List<string>();
            if (string.IsNullOrEmpty(rawFilterText)) return terms;
            string[] parts = rawFilterText.Split(new char[] { '|' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < parts.Length; i++)
            {
                string t = parts[i].Trim();
                if (t.Length > 0)
                {
                    terms.Add(t);
                }
            }
            return terms;
        }

        private static bool MatchesFindContains(string findContains, string name, string autoId, string className, string currentValue)
        {
            if (string.IsNullOrEmpty(findContains)) return true;
            List<string> terms = ParseFilterTextTerms(findContains);
            if (terms.Count == 0) return true;
            string safeName = name ?? "";
            string safeAid = autoId ?? "";
            string safeCls = className ?? "";
            for (int i = 0; i < terms.Count; i++)
            {
                string t = terms[i];
                if ((safeName.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) ||
                    (safeAid.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) ||
                    (safeCls.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) ||
                    (currentValue != null && currentValue.IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) ||
                    MatchesCascadeSingleTerm(safeName, t))
                {
                    return true;
                }
            }
            return false;
        }

        private static bool TryParseRegionRect(object rawRegion, int refW, int refH, out int rx, out int ry, out int rw, out int rh)
        {
            return TryResolveSpatialRect(rawRegion, refW, refH, out rx, out ry, out rw, out rh);
        }

        private static SnapshotOptions ParseSnapshotOptions(Dictionary<string, object> p, IntPtr targetHwnd)
        {
            SnapshotOptions opts = new SnapshotOptions();
            int defaultMaxDepth = (IsShellTrayOrOverflowWindow(targetHwnd) ||
                string.Equals(NativeMethods.GetWindowClass(targetHwnd), "Xaml_WindowedPopupClass", StringComparison.OrdinalIgnoreCase))
                ? 14
                : 8;

            opts.HasExplicitMaxDepth = (p != null && p.ContainsKey("max_depth") && p["max_depth"] != null);
            opts.MaxDepth = opts.HasExplicitMaxDepth ? GetIntParam(p, "max_depth", defaultMaxDepth) : defaultMaxDepth;

            int maxBytes = GetIntParam(p, "max_bytes", DEFAULT_SNAPSHOT_MAX_BYTES);
            if (maxBytes < MIN_SNAPSHOT_MAX_BYTES) maxBytes = MIN_SNAPSHOT_MAX_BYTES;
            if (maxBytes > MAX_SNAPSHOT_MAX_BYTES) maxBytes = MAX_SNAPSHOT_MAX_BYTES;
            opts.MaxBytes = maxBytes;

            int maxNodes = GetIntParam(p, "max_nodes", DEFAULT_SNAPSHOT_MAX_NODES);
            if (maxNodes < MIN_SNAPSHOT_MAX_NODES) maxNodes = MIN_SNAPSHOT_MAX_NODES;
            if (maxNodes > MAX_SNAPSHOT_MAX_NODES) maxNodes = MAX_SNAPSHOT_MAX_NODES;
            opts.MaxNodes = maxNodes;

            opts.Diff = GetBoolParam(p, "diff", false);
            opts.IncludePatterns = GetBoolParam(p, "include_patterns", true);
            opts.Compact = GetBoolParam(p, "compact", false);

            bool hasInteractiveOnly = (p != null && p.ContainsKey("interactive_only") && p["interactive_only"] != null);
            bool hasOnlyInteractive = (p != null && p.ContainsKey("only_interactive") && p["only_interactive"] != null);
            opts.HasExplicitInteractiveOnly = hasInteractiveOnly;
            opts.InteractiveOnly = hasInteractiveOnly
                ? GetBoolParam(p, "interactive_only", false)
                : GetBoolParam(p, "only_interactive", false);
            opts.LegacyOnlyInteractive = !hasInteractiveOnly && hasOnlyInteractive && opts.InteractiveOnly;

            opts.FilterText = GetStringParam(p, "filter_text", "").Trim();
            opts.FilterTextTerms = ParseFilterTextTerms(opts.FilterText);

            if (p != null && p.ContainsKey("region") && p["region"] != null)
            {
                NativeMethods.RECT regRef = GetSpatialReferenceRect(targetHwnd);
                int regRefW = Math.Max(1, regRef.Right - regRef.Left);
                int regRefH = Math.Max(1, regRef.Bottom - regRef.Top);
                int rx;
                int ry;
                int rw;
                int rh;
                if (TryParseRegionRect(p["region"], regRefW, regRefH, out rx, out ry, out rw, out rh))
                {
                    opts.HasRegion = true;
                    opts.RegionX = rx;
                    opts.RegionY = ry;
                    opts.RegionW = rw;
                    opts.RegionH = rh;
                }
            }

            opts.FilterTypes = GetStringSetParam(p, "filter_types");
            opts.ShellTarget = GetStringParam(p, "shell_target", GetStringParam(p, "target", "")).Trim().ToLowerInvariant();
            return opts;
        }

        private static bool MatchesSnapshotFilters(CollectedSnapshotNode node, SnapshotOptions opts)
        {
            if (node == null || opts == null) return false;

            if (opts.FilterTypes != null && opts.FilterTypes.Count > 0 && !opts.FilterTypes.Contains(node.Role))
            {
                return false;
            }

            if (opts.InteractiveOnly)
            {
                bool isInter = opts.LegacyOnlyInteractive ? node.IsInteractiveLegacy : node.IsInteractiveStrict;
                bool skipInter = opts.LegacyOnlyInteractive ? node.SkipWhenInteractiveLegacy : node.SkipWhenInteractiveStrict;
                if (!isInter || skipInter)
                {
                    return false;
                }
            }

            if (opts.HasRegion)
            {
                if (opts.RegionW <= 0 || opts.RegionH <= 0 || node.Width <= 0 || node.Height <= 0)
                {
                    return false;
                }
                int nodeRight = node.RelLeft + node.Width;
                int nodeBottom = node.RelTop + node.Height;
                int regRight = opts.RegionX + opts.RegionW;
                int regBottom = opts.RegionY + opts.RegionH;
                if (node.RelLeft >= regRight || nodeRight <= opts.RegionX ||
                    node.RelTop >= regBottom || nodeBottom <= opts.RegionY)
                {
                    return false;
                }
            }

            if (opts.FilterTextTerms != null && opts.FilterTextTerms.Count > 0)
            {
                bool textHit = false;
                for (int i = 0; i < opts.FilterTextTerms.Count; i++)
                {
                    string term = opts.FilterTextTerms[i];
                    if ((!string.IsNullOrEmpty(node.Name) && (node.Name.IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0 || MatchesCascadeSingleTerm(node.Name, term))) ||
                        (!string.IsNullOrEmpty(node.CurrentValue) && node.CurrentValue.IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0) ||
                        (!string.IsNullOrEmpty(node.Role) && node.Role.IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0) ||
                        (!string.IsNullOrEmpty(node.AutoId) && node.AutoId.IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0))
                    {
                        textHit = true;
                        break;
                    }
                }
                if (!textHit)
                {
                    return false;
                }
            }

            return true;
        }

        private static bool IsSnapshotNodeModified(SnapshotBaselineNode prev, CollectedSnapshotNode cur)
        {
            if (prev == null || cur == null) return true;
            if (!string.Equals(prev.CurrentValue ?? "", cur.CurrentValue ?? "", StringComparison.Ordinal)) return true;
            if (!string.Equals(prev.Name ?? "", cur.Name ?? "", StringComparison.Ordinal)) return true;
            if (!string.Equals(prev.ActString ?? "", cur.ActString ?? "", StringComparison.Ordinal)) return true;
            if (prev.IsEnabled != cur.IsEnabled || prev.IsOffscreen != cur.IsOffscreen) return true;
            if (Math.Abs(prev.RelLeft - cur.RelLeft) > 2 ||
                Math.Abs(prev.RelTop - cur.RelTop) > 2 ||
                Math.Abs(prev.Width - cur.Width) > 2 ||
                Math.Abs(prev.Height - cur.Height) > 2)
            {
                return true;
            }
            return false;
        }

        private static int EstimateJsonStringByteCost(string s)
        {
            if (string.IsNullOrEmpty(s)) return 4;
            int bytes = Encoding.UTF8.GetByteCount(s) + 4;
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if (c == '"' || c == '\\')
                {
                    bytes += 1;
                }
                else if (c < 0x20)
                {
                    bytes += 5;
                }
            }
            return bytes;
        }

        private static string FormatTruncationFooter(int omittedNodes, int maxBytes, int maxNodes)
        {
            return string.Format(
                CultureInfo.InvariantCulture,
                "... [TRUNCATED: +{0} more nodes (cap {1}B/{2}); use filter_text, region, interactive_only or cu_inspect(mode:'find')]",
                omittedNodes,
                maxBytes,
                maxNodes);
        }

        private static List<string> ApplyHardCapToCandidates(
            List<SnapshotOutputCandidate> candidates,
            int maxBytes,
            int maxNodes,
            out int returnedNodes,
            out int omittedNodes,
            out bool truncated)
        {
            List<string> output = new List<string>();
            returnedNodes = 0;
            omittedNodes = 0;
            truncated = false;

            if (candidates == null || candidates.Count == 0)
            {
                return output;
            }

            int totalCount = candidates.Count;
            int totalBytes = 2;
            for (int i = 0; i < totalCount; i++)
            {
                totalBytes += candidates[i].ByteCost;
            }

            if (totalCount <= maxNodes && totalBytes <= maxBytes)
            {
                for (int i = 0; i < totalCount; i++)
                {
                    output.Add(candidates[i].Line);
                }
                returnedNodes = totalCount;
                omittedNodes = 0;
                truncated = false;
                return output;
            }

            string maxFooter = FormatTruncationFooter(totalCount, maxBytes, maxNodes);
            int footerReserve = EstimateJsonStringByteCost(maxFooter);
            int budgetBytes = Math.Max(0, maxBytes - 2 - footerReserve);

            bool[] selected = new bool[totalCount];
            int usedNodes = 0;
            int usedBytes = 0;

            // Pass 1: Interactive nodes first, preserving natural reading order
            for (int i = 0; i < totalCount && usedNodes < maxNodes; i++)
            {
                if (!candidates[i].IsPriorityInteractive) continue;
                int cost = candidates[i].ByteCost;
                if (usedBytes + cost <= budgetBytes)
                {
                    selected[i] = true;
                    usedNodes++;
                    usedBytes += cost;
                }
            }

            // Pass 2: Passive nodes (e.g. Text/containers) while budget allows
            for (int i = 0; i < totalCount && usedNodes < maxNodes; i++)
            {
                if (selected[i]) continue;
                int cost = candidates[i].ByteCost;
                if (usedBytes + cost <= budgetBytes)
                {
                    selected[i] = true;
                    usedNodes++;
                    usedBytes += cost;
                }
            }

            for (int i = 0; i < totalCount; i++)
            {
                if (selected[i])
                {
                    output.Add(candidates[i].Line);
                }
            }

            returnedNodes = usedNodes;
            omittedNodes = totalCount - usedNodes;
            truncated = omittedNodes > 0;
            if (truncated)
            {
                output.Add(FormatTruncationFooter(omittedNodes, maxBytes, maxNodes));
            }
            return output;
        }

        private static void ReleaseCollectedNodes(List<CollectedSnapshotNode> nodes)
        {
            if (nodes == null) return;
            for (int i = 0; i < nodes.Count; i++)
            {
                CollectedSnapshotNode n = nodes[i];
                if (n != null && n.ElementPtr != IntPtr.Zero)
                {
                    UiaCom.SafeRelease(ref n.ElementPtr);
                }
            }
            nodes.Clear();
        }

        private static bool PassesRegionFilter(int relLeft, int relTop, int width, int height, SnapshotOptions opts)
        {
            if (opts == null || !opts.HasRegion) return true;
            if (opts.RegionW <= 0 || opts.RegionH <= 0 || width <= 0 || height <= 0)
            {
                return false;
            }
            int nodeRight = relLeft + width;
            int nodeBottom = relTop + height;
            int regRight = opts.RegionX + opts.RegionW;
            int regBottom = opts.RegionY + opts.RegionH;
            return !(relLeft >= regRight || nodeRight <= opts.RegionX ||
                     relTop >= regBottom || nodeBottom <= opts.RegionY);
        }

        private static string NormalizeAggregatedTextFragment(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return "";
            int maxScan = ITEM_TEXT_AGG_MAX_CHARS + 8;
            StringBuilder sb = new StringBuilder(Math.Min(raw.Length, maxScan));
            bool prevSpace = true;
            for (int i = 0; i < raw.Length; i++)
            {
                char c = raw[i];
                if (char.IsWhiteSpace(c))
                {
                    if (!prevSpace)
                    {
                        sb.Append(' ');
                        prevSpace = true;
                    }
                }
                else
                {
                    sb.Append(c);
                    prevSpace = false;
                }
                if (sb.Length >= maxScan)
                {
                    break;
                }
            }
            return sb.ToString().Trim();
        }

        private static void CollectDescendantTextParts(
            IntPtr walker,
            IntPtr parentEl,
            int subDepth,
            ref int visitedNodes,
            ref int accumulatedChars,
            List<string> parts)
        {
            if (walker == IntPtr.Zero || parentEl == IntPtr.Zero || subDepth > ITEM_TEXT_AGG_MAX_DEPTH)
            {
                return;
            }
            if (visitedNodes >= ITEM_TEXT_AGG_MAX_NODES ||
                parts.Count >= ITEM_TEXT_AGG_MAX_PARTS ||
                accumulatedChars >= ITEM_TEXT_AGG_MAX_CHARS + 32)
            {
                return;
            }

            IntPtr child = UiaCom.WalkerGetFirstChild(walker, parentEl);
            try
            {
                while (child != IntPtr.Zero)
                {
                    if (visitedNodes >= ITEM_TEXT_AGG_MAX_NODES ||
                        parts.Count >= ITEM_TEXT_AGG_MAX_PARTS ||
                        accumulatedChars >= ITEM_TEXT_AGG_MAX_CHARS + 32)
                    {
                        break;
                    }

                    visitedNodes++;
                    IntPtr nextSibling = UiaCom.WalkerGetNextSibling(walker, child);
                    try
                    {
                        int childCt = UiaCom.GetElementControlType(child);
                        if (childCt == UIA_CT_TEXT)
                        {
                            if (!UiaCom.GetElementIsOffscreen(child))
                            {
                                string fragment = NormalizeAggregatedTextFragment(UiaCom.GetElementName(child));
                                if (fragment.Length > 0 &&
                                    (parts.Count == 0 || !string.Equals(parts[parts.Count - 1], fragment, StringComparison.OrdinalIgnoreCase)))
                                {
                                    parts.Add(fragment);
                                    accumulatedChars += fragment.Length + 3;
                                }
                            }
                        }
                        else if (subDepth < ITEM_TEXT_AGG_MAX_DEPTH &&
                                 childCt != UIA_CT_DATA_ITEM &&
                                 childCt != UIA_CT_LIST_ITEM &&
                                 childCt != UIA_CT_TREE_ITEM)
                        {
                            CollectDescendantTextParts(
                                walker,
                                child,
                                subDepth + 1,
                                ref visitedNodes,
                                ref accumulatedChars,
                                parts);
                        }
                    }
                    catch
                    {
                        // Best-effort: ignore transient COM errors on descendant text probes
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref child);
                    }
                    child = nextSibling;
                }
            }
            finally
            {
                UiaCom.SafeRelease(ref child);
            }
        }

        private static string AggregateDescendantTextForItem(IntPtr walker, IntPtr itemEl)
        {
            if (walker == IntPtr.Zero || itemEl == IntPtr.Zero) return "";
            List<string> parts = new List<string>(ITEM_TEXT_AGG_MAX_PARTS);
            int visitedNodes = 0;
            int accumulatedChars = 0;
            CollectDescendantTextParts(walker, itemEl, 1, ref visitedNodes, ref accumulatedChars, parts);
            if (parts.Count == 0) return "";
            string joined = string.Join(" - ", parts.ToArray());
            if (joined.Length <= ITEM_TEXT_AGG_MAX_CHARS)
            {
                return joined;
            }
            return joined.Substring(0, ITEM_TEXT_AGG_MAX_CHARS - 3).TrimEnd() + "...";
        }

        private IntPtr TryResolveUiaRootViaDesktopPidFallback(IntPtr targetHwnd, IntPtr cacheReq)
        {
            if (_uia2 == IntPtr.Zero || targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return IntPtr.Zero;
            }

            // 1. For UWP ApplicationFrameWindow, check for hosted Windows.UI.Core.CoreWindow child HWND first
            IntPtr coreChildHwnd = IntPtr.Zero;
            uint corePid = 0;
            NativeMethods.EnumChildWindows(targetHwnd, delegate(IntPtr child, IntPtr lp)
            {
                string cls = NativeMethods.GetWindowClass(child);
                if (string.Equals(cls, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase))
                {
                    coreChildHwnd = child;
                    NativeMethods.GetWindowThreadProcessId(child, out corePid);
                    return false;
                }
                return true;
            }, IntPtr.Zero);

            if (coreChildHwnd != IntPtr.Zero)
            {
                IntPtr coreEl = cacheReq != IntPtr.Zero
                    ? UiaCom.ElementFromHandleBuildCache(_uia2, coreChildHwnd, cacheReq)
                    : UiaCom.ElementFromHandle(_uia2, coreChildHwnd);
                if (coreEl != IntPtr.Zero)
                {
                    return coreEl;
                }
            }

            // 2. Walk direct children of Desktop Root filtering by HWND or PID (like inspect.exe)
            uint targetPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetHwnd, out targetPid);
            string targetTitle = NativeMethods.GetWindowTitle(targetHwnd);
            NativeMethods.RECT targetRc;
            bool hasTargetRc = NativeMethods.GetWindowRect(targetHwnd, out targetRc);

            IntPtr desktopRoot = UiaCom.GetRootElement(_uia2);
            if (desktopRoot == IntPtr.Zero) return IntPtr.Zero;

            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            IntPtr bestMatch = IntPtr.Zero;
            try
            {
                if (walker != IntPtr.Zero)
                {
                    IntPtr child = cacheReq != IntPtr.Zero
                        ? UiaCom.WalkerGetFirstChildBuildCache(walker, desktopRoot, cacheReq)
                        : UiaCom.WalkerGetFirstChild(walker, desktopRoot);
                    while (child != IntPtr.Zero)
                    {
                        IntPtr next = cacheReq != IntPtr.Zero
                            ? UiaCom.WalkerGetNextSiblingBuildCache(walker, child, cacheReq)
                            : UiaCom.WalkerGetNextSibling(walker, child);
                        bool keep = false;
                        try
                        {
                            IntPtr childHwnd = cacheReq != IntPtr.Zero
                                ? UiaCom.GetCachedNativeHwnd(child)
                                : UiaCom.GetElementNativeHwnd(child);
                            if (childHwnd == targetHwnd || (coreChildHwnd != IntPtr.Zero && childHwnd == coreChildHwnd))
                            {
                                UiaCom.SafeRelease(ref bestMatch);
                                bestMatch = child;
                                keep = true;
                                UiaCom.SafeRelease(ref next);
                                break;
                            }

                            int childPid = UiaCom.GetElementProcessId(child);
                            if ((targetPid != 0 && childPid == (int)targetPid) ||
                                (corePid != 0 && childPid == (int)corePid))
                            {
                                string childName = cacheReq != IntPtr.Zero
                                    ? UiaCom.GetCachedName(child)
                                    : UiaCom.GetElementName(child);
                                bool titleMatches = !string.IsNullOrEmpty(targetTitle) &&
                                    !string.IsNullOrEmpty(childName) &&
                                    string.Equals(childName.Trim(), targetTitle.Trim(), StringComparison.OrdinalIgnoreCase);
                                bool boundsOverlap = false;
                                if (hasTargetRc)
                                {
                                    NativeMethods.RECT cRc = cacheReq != IntPtr.Zero
                                        ? UiaCom.GetCachedBounds(child)
                                        : UiaCom.GetElementBounds(child);
                                    boundsOverlap = (cRc.Right > targetRc.Left && cRc.Left < targetRc.Right &&
                                                     cRc.Bottom > targetRc.Top && cRc.Top < targetRc.Bottom);
                                }
                                if (titleMatches || (bestMatch == IntPtr.Zero && boundsOverlap))
                                {
                                    UiaCom.SafeRelease(ref bestMatch);
                                    bestMatch = child;
                                    keep = true;
                                    if (titleMatches)
                                    {
                                        UiaCom.SafeRelease(ref next);
                                        break;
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
                }
            }
            finally
            {
                UiaCom.SafeRelease(ref walker);
                UiaCom.SafeRelease(ref desktopRoot);
            }

            return bestMatch;
        }

        private void CollectUiaTreeForSnapshot(
            IntPtr walker,
            IntPtr cacheReq,
            IntPtr currentEl,
            int depth,
            int maxDepth,
            int walkNodeCap,
            bool hasFilterTypes,
            string containerContext,
            string parentStructHash,
            Dictionary<string, int> siblingLocalCounts,
            ref bool walkTruncated,
            ref bool hasOpaqueCanvas,
            ref long maxOpaqueCanvasArea,
            List<CollectedSnapshotNode> collectedNodes,
            int winLeft,
            int winTop,
            int wrapperBudget,
            SnapshotOptions opts)
        {
            if (currentEl == IntPtr.Zero || depth > maxDepth)
            {
                return;
            }
            if (collectedNodes.Count >= walkNodeCap)
            {
                walkTruncated = true;
                return;
            }

            bool useCache = (cacheReq != IntPtr.Zero);
            int ct = useCache ? UiaCom.GetCachedControlType(currentEl) : UiaCom.GetElementControlType(currentEl);
            string role = UiaCom.ControlTypeIdToRole(ct);
            string name = useCache ? UiaCom.GetCachedName(currentEl) : UiaCom.GetElementName(currentEl);
            string autoId = useCache ? UiaCom.GetCachedAutomationId(currentEl) : UiaCom.GetElementAutomationId(currentEl);
            string className = useCache ? UiaCom.GetCachedClassName(currentEl) : UiaCom.GetElementClassName(currentEl);
            IntPtr nativeHwnd = useCache ? UiaCom.GetCachedNativeHwnd(currentEl) : UiaCom.GetElementNativeHwnd(currentEl);
            bool isEnabled = useCache ? UiaCom.GetCachedIsEnabled(currentEl) : UiaCom.GetElementIsEnabled(currentEl);
            bool isOffscreen = useCache ? UiaCom.GetCachedIsOffscreen(currentEl) : UiaCom.GetElementIsOffscreen(currentEl);
            NativeMethods.RECT bounds = useCache ? UiaCom.GetCachedBounds(currentEl) : UiaCom.GetElementBounds(currentEl);
            int w = bounds.Right - bounds.Left;
            int h = bounds.Bottom - bounds.Top;

            if ((ct == UIA_CT_DATA_ITEM || ct == UIA_CT_LIST_ITEM || ct == UIA_CT_TREE_ITEM) &&
                string.IsNullOrWhiteSpace(name) &&
                !isOffscreen && w > 0 && h > 0 &&
                walker != IntPtr.Zero &&
                PassesRegionFilter(bounds.Left - winLeft, bounds.Top - winTop, w, h, opts))
            {
                string aggregatedText = AggregateDescendantTextForItem(walker, currentEl);
                if (!string.IsNullOrEmpty(aggregatedText))
                {
                    name = aggregatedText;
                }
            }

            string structKey;
            if (depth == 0)
            {
                structKey = "root|" + role;
            }
            else
            {
                string localIdentity;
                if (!string.IsNullOrWhiteSpace(autoId))
                {
                    localIdentity = role + "|a:" + autoId.Trim();
                }
                else if (!string.IsNullOrWhiteSpace(name))
                {
                    localIdentity = role + "|n:" + name.Trim();
                }
                else
                {
                    localIdentity = role + "|c:" + (className ?? "").Trim();
                }

                int occ = 1;
                if (siblingLocalCounts != null)
                {
                    int prevOcc;
                    if (siblingLocalCounts.TryGetValue(localIdentity, out prevOcc))
                    {
                        occ = prevOcc + 1;
                    }
                    siblingLocalCounts[localIdentity] = occ;
                }
                structKey = parentStructHash + ">" + localIdentity + "#" + occ.ToString(CultureInfo.InvariantCulture);
            }
            string myStructHash = ComputeFnv1a64Hex(structKey);

            string currentValue = null;
            List<string> patterns = InspectElementPatterns(currentEl, ct, name, true, out currentValue);

            bool hasInteractiveUiaPattern = false;
            bool hasMsaaPattern = false;
            for (int pi = 0; pi < patterns.Count; pi++)
            {
                if (string.Equals(patterns[pi], "LegacyMSAA", StringComparison.OrdinalIgnoreCase))
                {
                    hasMsaaPattern = true;
                }
                else
                {
                    hasInteractiveUiaPattern = true;
                }
            }
            bool isInteractiveRole = InteractiveRoleNames.Contains(role);
            bool isKeyboardFocusable = useCache ? UiaCom.GetCachedIsKeyboardFocusable(currentEl) : UiaCom.GetElementIsKeyboardFocusable(currentEl);
            bool isSmartDisplayNode =
                (role == "Text" || role == "Edit" || role == "Document" || role == "StatusBar") &&
                ((autoId != null && autoId.Length > 0) || (currentValue != null && currentValue.Length > 0));
            bool hasMeaningfulIdentity =
                !string.IsNullOrWhiteSpace(name) ||
                !string.IsNullOrWhiteSpace(autoId) ||
                string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase);
            bool isVisibleCustomContainer =
                (string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase)) &&
                w > 10 && h > 10 && !isOffscreen && hasMeaningfulIdentity;

            bool isSeparator = string.Equals(role, "Separator", StringComparison.OrdinalIgnoreCase);
            bool isDecorativeImage =
                string.Equals(role, "Image", StringComparison.OrdinalIgnoreCase) &&
                !hasInteractiveUiaPattern &&
                !isKeyboardFocusable &&
                !hasFilterTypes;
            bool isDisabledEmpty = !isEnabled && string.IsNullOrEmpty(currentValue);

            bool skipStrict = isOffscreen || w <= 0 || h <= 0 || isSeparator || isDecorativeImage;
            bool skipLegacy = skipStrict || isDisabledEmpty;
            bool isInteractiveStrict = hasInteractiveUiaPattern || isInteractiveRole;
            bool isInteractiveLegacy = hasInteractiveUiaPattern || isInteractiveRole || isKeyboardFocusable || isSmartDisplayNode || isVisibleCustomContainer;
            bool isPriorityInteractive =
                !skipStrict &&
                (isInteractiveRole ||
                 hasInteractiveUiaPattern ||
                 (hasMsaaPattern && !string.Equals(role, "Text", StringComparison.OrdinalIgnoreCase)));

            if (!isDecorativeImage)
            {
                string contextHint = null;
                bool isContextRole =
                    string.Equals(role, "Edit", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "ComboBox", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "List", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase);
                if (isInteractiveLegacy && isContextRole)
                {
                    bool emptyAid = string.IsNullOrWhiteSpace(autoId);
                    bool emptyName = string.IsNullOrWhiteSpace(name);
                    bool nameEqualsVal = !emptyName && !string.IsNullOrEmpty(currentValue) &&
                        string.Equals(name.Trim(), currentValue.Trim(), StringComparison.OrdinalIgnoreCase);
                    if (emptyAid || emptyName || nameEqualsVal)
                    {
                        contextHint = BuildLightweightControlContext(currentEl, name, currentValue, containerContext);
                    }
                }

                Marshal.AddRef(currentEl);
                CollectedSnapshotNode node = new CollectedSnapshotNode();
                node.ElementPtr = currentEl;
                node.NativeHwnd = nativeHwnd;
                node.StructKey = structKey;
                node.Role = role;
                node.Name = name ?? "";
                node.AutoId = autoId ?? "";
                node.ClassName = className ?? "";
                node.Bounds = bounds;
                node.RelLeft = bounds.Left - winLeft;
                node.RelTop = bounds.Top - winTop;
                node.Width = w;
                node.Height = h;
                node.Patterns = patterns;
                node.IsEnabled = isEnabled;
                node.IsOffscreen = isOffscreen;
                node.CurrentValue = currentValue;
                node.ContextHint = contextHint;
                node.ActString = BuildActString(patterns, isEnabled, isOffscreen, true);
                node.IsInteractiveStrict = isInteractiveStrict;
                node.IsInteractiveLegacy = isInteractiveLegacy;
                node.SkipWhenInteractiveStrict = skipStrict;
                node.SkipWhenInteractiveLegacy = skipLegacy;
                node.IsPriorityInteractive = isPriorityInteractive;
                collectedNodes.Add(node);
            }

            bool isEditableTextDoc =
                string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase) &&
                (hasInteractiveUiaPattern ||
                 string.Equals(className, "RichEditD2DPT", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(className, "Edit", StringComparison.OrdinalIgnoreCase));

            bool isOpaqueCanvasCandidate =
                !isOffscreen &&
                !isEditableTextDoc &&
                w > 120 &&
                h > 120 &&
                (string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase));

            bool isAnonymousWrapper =
                depth > 0 &&
                wrapperBudget > 0 &&
                !isOffscreen &&
                ((string.IsNullOrWhiteSpace(name) &&
                  (string.Equals(role, "List", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Group", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "ToolBar", StringComparison.OrdinalIgnoreCase))) ||
                 (depth >= maxDepth &&
                  (string.Equals(role, "List", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "ToolBar", StringComparison.OrdinalIgnoreCase))));

            if ((depth >= maxDepth && !isAnonymousWrapper) || collectedNodes.Count >= walkNodeCap)
            {
                if (collectedNodes.Count >= walkNodeCap)
                {
                    walkTruncated = true;
                }
                if (isOpaqueCanvasCandidate && walker != IntPtr.Zero)
                {
                    long candArea = (long)w * (long)h;
                    if (!hasOpaqueCanvas || candArea > maxOpaqueCanvasArea)
                    {
                        IntPtr probeChild = UiaCom.WalkerGetFirstChild(walker, currentEl);
                        if (probeChild == IntPtr.Zero)
                        {
                            hasOpaqueCanvas = true;
                            if (candArea > maxOpaqueCanvasArea)
                            {
                                maxOpaqueCanvasArea = candArea;
                            }
                        }
                        else
                        {
                            UiaCom.SafeRelease(ref probeChild);
                        }
                    }
                }
                return;
            }

            int nextDepth = isAnonymousWrapper ? depth : (depth + 1);
            int nextWrapperBudget = isAnonymousWrapper ? (wrapperBudget - 1) : wrapperBudget;

            string childContainerContext = containerContext;
            if (depth > 0 && !string.IsNullOrEmpty(name))
            {
                if (string.Equals(role, "ToolBar", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Group", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "MenuBar", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Menu", StringComparison.OrdinalIgnoreCase))
                {
                    string trimmedCont = name.Trim();
                    if (trimmedCont.Length > 0)
                    {
                        childContainerContext = trimmedCont;
                    }
                }
            }

            Dictionary<string, int> childLocalCounts = new Dictionary<string, int>(StringComparer.Ordinal);
            IntPtr child = useCache
                ? UiaCom.WalkerGetFirstChildBuildCache(walker, currentEl, cacheReq)
                : UiaCom.WalkerGetFirstChild(walker, currentEl);
            if (child == IntPtr.Zero && isOpaqueCanvasCandidate)
            {
                hasOpaqueCanvas = true;
                long candArea = (long)w * (long)h;
                if (candArea > maxOpaqueCanvasArea)
                {
                    maxOpaqueCanvasArea = candArea;
                }
            }
            while (child != IntPtr.Zero)
            {
                if (collectedNodes.Count >= walkNodeCap)
                {
                    walkTruncated = true;
                    UiaCom.SafeRelease(ref child);
                    break;
                }
                IntPtr nextSibling = useCache
                    ? UiaCom.WalkerGetNextSiblingBuildCache(walker, child, cacheReq)
                    : UiaCom.WalkerGetNextSibling(walker, child);
                try
                {
                    CollectUiaTreeForSnapshot(
                        walker,
                        cacheReq,
                        child,
                        nextDepth,
                        maxDepth,
                        walkNodeCap,
                        hasFilterTypes,
                        childContainerContext,
                        myStructHash,
                        childLocalCounts,
                        ref walkTruncated,
                        ref hasOpaqueCanvas,
                        ref maxOpaqueCanvasArea,
                        collectedNodes,
                        winLeft,
                        winTop,
                        nextWrapperBudget,
                        opts);
                }
                finally
                {
                    UiaCom.SafeRelease(ref child);
                }
                child = nextSibling;
            }
            if (child != IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref child);
            }
        }

        private Dictionary<string, object> BuildWindowNotFoundResult(string context, IntPtr attemptedHwnd)
        {
            Dictionary<string, object> nf = new Dictionary<string, object>();
            nf["ok"] = false;
            nf["error_code"] = "WINDOW_NOT_FOUND";
            nf["error"] = BuildTargetWindowNotFoundMessage(context);
            string hint = "Use cu_observe to list active windows and pass an exact hwnd, process, or title_contains.";
            if (attemptedHwnd != IntPtr.Zero && IsKnownUwpOrRecentlyMinimizedHwnd(attemptedHwnd))
            {
                hint += " Nota UWP: le finestre UWP (ApplicationFrameWindow) minimizzate/sospese possono cambiare HWND; usa cu_observe o cu_run(action:'launch_app').";
            }
            nf["recovery_hint"] = hint;
            List<Dictionary<string, object>> avail = BuildTopAvailableWindows(5);
            if (avail != null && avail.Count > 0)
            {
                nf["available_windows"] = avail;
            }
            return nf;
        }

        internal Dictionary<string, object> HandleSnapshot(Dictionary<string, object> p)
        {
            return HandleSnapshot(p, null);
        }

        internal Dictionary<string, object> HandleSnapshot(Dictionary<string, object> p, SnapshotOptions explicitOptions)
        {
            Stopwatch sw = Stopwatch.StartNew();
            bool excludeHarness = GetExcludeHarnessParam(p, true);
            IntPtr targetHwnd = ResolveWindowHwnd(p);
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                sw.Stop();
                return BuildWindowNotFoundResult("cu_snapshot", targetHwnd);
            }
            if (excludeHarness && IsWindowAntigravity(targetHwnd))
            {
                throw new InvalidOperationException("Target window belongs to Antigravity.exe (blocked by exclude_harness=true). Pass exclude_harness=false to override.");
            }

            FocusTelemetryState before = CaptureTelemetryState(targetHwnd);
            bool autoUnminimized = EnsureWindowUnminimized(targetHwnd, p);
            NativeMethods.RECT winRc;
            if (!NativeMethods.GetWindowRect(targetHwnd, out winRc))
            {
                winRc = new NativeMethods.RECT();
            }

            SnapshotOptions opts = explicitOptions ?? ParseSnapshotOptions(p, targetHwnd);
            string targetWinClass = NativeMethods.GetWindowClass(targetHwnd);
            int defaultMaxDepth = (IsShellTrayOrOverflowWindow(targetHwnd) ||
                string.Equals(targetWinClass, "Microsoft.UI.Content.PopupWindowSiteBridge", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(targetWinClass, "Xaml_WindowedPopupClass", StringComparison.OrdinalIgnoreCase))
                ? 14
                : 8;
            if (!opts.HasExplicitMaxDepth) opts.MaxDepth = defaultMaxDepth;
            if (opts.MaxBytes < MIN_SNAPSHOT_MAX_BYTES) opts.MaxBytes = MIN_SNAPSHOT_MAX_BYTES;
            if (opts.MaxBytes > MAX_SNAPSHOT_MAX_BYTES) opts.MaxBytes = MAX_SNAPSHOT_MAX_BYTES;
            if (opts.MaxNodes < MIN_SNAPSHOT_MAX_NODES) opts.MaxNodes = MIN_SNAPSHOT_MAX_NODES;
            if (opts.MaxNodes > MAX_SNAPSHOT_MAX_NODES) opts.MaxNodes = MAX_SNAPSHOT_MAX_NODES;
            if (opts.FilterTextTerms == null) opts.FilterTextTerms = new List<string>();
            if (opts.FilterTextTerms.Count == 0 && !string.IsNullOrEmpty(opts.FilterText))
            {
                opts.FilterTextTerms = ParseFilterTextTerms(opts.FilterText);
            }

            int walkNodeCap = Math.Max(800, opts.MaxNodes * 3);
            bool hasFilterTypes = (opts.FilterTypes != null && opts.FilterTypes.Count > 0);
            bool anyFilterActive = opts.HasActiveFilter;

            IntPtr cacheReq = UiaCom.CreateSnapshotCacheRequest(_uia2);
            IntPtr rootEl = cacheReq != IntPtr.Zero
                ? UiaCom.ElementFromHandleBuildCache(_uia2, targetHwnd, cacheReq)
                : UiaCom.ElementFromHandle(_uia2, targetHwnd);
            if (rootEl == IntPtr.Zero)
            {
                rootEl = TryResolveUiaRootViaDesktopPidFallback(targetHwnd, cacheReq);
            }
            if (rootEl == IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref cacheReq);
                throw new InvalidOperationException("UIAutomation ElementFromHandle failed for HWND " + FormatHwnd(targetHwnd));
            }

            List<CollectedSnapshotNode> allNodes = new List<CollectedSnapshotNode>();
            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            bool walkTruncated = false;
            bool hasOpaqueCanvas = false;
            long maxOpaqueCanvasArea = 0;

            SnapshotSession session = null;
            List<string> outputNodes = new List<string>();
            int totalNodes = 0;
            int interactiveCount = 0;
            int returnedNodes = 0;
            int omittedNodes = 0;
            bool truncated = false;
            bool isDiff = false;
            int changesCount = 0;
            string diffFallbackReason = null;
            bool filterFallback = false;
            string filterFallbackReason = null;
            bool isMinimized = false;
            string winClass = "";
            string procName = "";
            string winTitle = "";
            string viewportRectStr = null;

            try
            {
                CollectUiaTreeForSnapshot(
                    walker,
                    cacheReq,
                    rootEl,
                    0,
                    opts.MaxDepth,
                    walkNodeCap,
                    hasFilterTypes,
                    "",
                    "",
                    null,
                    ref walkTruncated,
                    ref hasOpaqueCanvas,
                    ref maxOpaqueCanvasArea,
                    allNodes,
                    winRc.Left,
                    winRc.Top,
                    6,
                    opts);

                if (autoUnminimized && allNodes.Count <= 2)
                {
                    Thread.Sleep(150);
                    NativeMethods.RECT refreshedRc;
                    if (NativeMethods.GetWindowRect(targetHwnd, out refreshedRc))
                    {
                        winRc = refreshedRc;
                    }
                    UiaCom.SafeRelease(ref rootEl);
                    rootEl = cacheReq != IntPtr.Zero
                        ? UiaCom.ElementFromHandleBuildCache(_uia2, targetHwnd, cacheReq)
                        : UiaCom.ElementFromHandle(_uia2, targetHwnd);
                    if (rootEl == IntPtr.Zero)
                    {
                        rootEl = TryResolveUiaRootViaDesktopPidFallback(targetHwnd, cacheReq);
                    }
                    if (rootEl != IntPtr.Zero)
                    {
                        ReleaseCollectedNodes(allNodes);
                        walkTruncated = false;
                        hasOpaqueCanvas = false;
                        maxOpaqueCanvasArea = 0;
                        CollectUiaTreeForSnapshot(
                            walker,
                            cacheReq,
                            rootEl,
                            0,
                            opts.MaxDepth,
                            walkNodeCap,
                            hasFilterTypes,
                            "",
                            "",
                            null,
                            ref walkTruncated,
                            ref hasOpaqueCanvas,
                            ref maxOpaqueCanvasArea,
                            allNodes,
                            winRc.Left,
                            winRc.Top,
                            6,
                            opts);
                    }
                }

                // Desktop-Root PID / CoreWindow fallback if ElementFromHandle yielded an empty UWP shell wrapper
                if (allNodes.Count <= 1 && NativeMethods.IsWindowVisible(targetHwnd) && !NativeMethods.IsIconic(targetHwnd))
                {
                    IntPtr fallbackRoot = TryResolveUiaRootViaDesktopPidFallback(targetHwnd, cacheReq);
                    if (fallbackRoot != IntPtr.Zero)
                    {
                        List<CollectedSnapshotNode> fallbackNodes = new List<CollectedSnapshotNode>();
                        bool fbTrunc = false;
                        bool fbOpaque = false;
                        long fbOpaqueArea = 0;
                        CollectUiaTreeForSnapshot(
                            walker,
                            cacheReq,
                            fallbackRoot,
                            0,
                            opts.MaxDepth,
                            walkNodeCap,
                            hasFilterTypes,
                            "",
                            "",
                            null,
                            ref fbTrunc,
                            ref fbOpaque,
                            ref fbOpaqueArea,
                            fallbackNodes,
                            winRc.Left,
                            winRc.Top,
                            6,
                            opts);
                        if (fallbackNodes.Count > allNodes.Count)
                        {
                            ReleaseCollectedNodes(allNodes);
                            allNodes = fallbackNodes;
                            walkTruncated = fbTrunc;
                            hasOpaqueCanvas = fbOpaque;
                            maxOpaqueCanvasArea = fbOpaqueArea;
                            UiaCom.SafeRelease(ref rootEl);
                            rootEl = fallbackRoot;
                        }
                        else
                        {
                            ReleaseCollectedNodes(fallbackNodes);
                            UiaCom.SafeRelease(ref fallbackRoot);
                        }
                    }
                }

                totalNodes = allNodes.Count;
                for (int i = 0; i < allNodes.Count; i++)
                {
                    if (allNodes[i].IsPriorityInteractive || allNodes[i].IsInteractiveStrict)
                    {
                        interactiveCount++;
                    }
                }
                isMinimized = NativeMethods.IsIconic(targetHwnd);
                winClass = NativeMethods.GetWindowClass(targetHwnd);
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(targetHwnd, out pid);
                string exePath = NativeMethods.QueryProcessExePath(pid);
                procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
                TrackKnownWindowMetadata(targetHwnd, winClass, procName);
                winTitle = NativeMethods.GetWindowTitle(targetHwnd);
                int envelopeReserve = 1280
                    + Encoding.UTF8.GetByteCount(winTitle ?? "")
                    + Encoding.UTF8.GetByteCount(procName ?? "")
                    + Encoding.UTF8.GetByteCount(winClass ?? "")
                    + 256;
                int nodesBudget = Math.Max(512, opts.MaxBytes - envelopeReserve);

                DeduplicateRedundantItemWrappers(allNodes);

                SnapshotBaseline baseline = FindSnapshotBaseline(targetHwnd, opts.ShellTarget, false);
                bool canAttemptDiff = opts.Diff && !anyFilterActive && baseline != null;
                bool preserveBaselineRefs = (baseline != null) && (opts.Diff || anyFilterActive);

                session = CreateNewSnapshotSession(targetHwnd, opts.InteractiveOnly, opts.Compact);
                int nextNodeIdx = 1;

                if (preserveBaselineRefs)
                {
                    HashSet<string> usedPreservedRefs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

                    // Pre-reserve preserved semantic keys so newly minted nodes do not collide on bare keys
                    for (int i = 0; i < allNodes.Count; i++)
                    {
                        SnapshotBaselineNode prevMatch;
                        if (baseline.ByStructKey.TryGetValue(allNodes[i].StructKey, out prevMatch) &&
                            prevMatch != null && !string.IsNullOrEmpty(prevMatch.RefId))
                        {
                            int pSid;
                            string pKey;
                            if (TryParsePrefixedRefId(prevMatch.RefId, out pSid, out pKey))
                            {
                                string pKeyLower = pKey.ToLowerInvariant();
                                if (!session.UsedSemanticKeys.ContainsKey(pKeyLower))
                                {
                                    session.UsedSemanticKeys[pKeyLower] = 1;
                                }
                            }
                        }
                    }

                    for (int i = 0; i < allNodes.Count; i++)
                    {
                        CollectedSnapshotNode cur = allNodes[i];
                        SnapshotBaselineNode prevMatch;
                        if (baseline.ByStructKey.TryGetValue(cur.StructKey, out prevMatch) &&
                            prevMatch != null &&
                            !string.IsNullOrEmpty(prevMatch.RefId) &&
                            !usedPreservedRefs.Contains(prevMatch.RefId))
                        {
                            usedPreservedRefs.Add(prevMatch.RefId);
                            cur.RefId = RegisterPreservedElementInSession(
                                session,
                                prevMatch.RefId,
                                cur.ElementPtr,
                                targetHwnd,
                                cur.NativeHwnd,
                                cur.Role,
                                cur.Name,
                                cur.AutoId,
                                cur.ClassName,
                                ref nextNodeIdx);
                        }
                        else
                        {
                            cur.RefId = RegisterElementInSession(
                                session,
                                cur.ElementPtr,
                                targetHwnd,
                                cur.NativeHwnd,
                                cur.Role,
                                cur.Name,
                                cur.AutoId,
                                cur.ClassName,
                                ref nextNodeIdx);
                        }
                    }
                }
                else
                {
                    for (int i = 0; i < allNodes.Count; i++)
                    {
                        CollectedSnapshotNode cur = allNodes[i];
                        cur.RefId = RegisterElementInSession(
                            session,
                            cur.ElementPtr,
                            targetHwnd,
                            cur.NativeHwnd,
                            cur.Role,
                            cur.Name,
                            cur.AutoId,
                            cur.ClassName,
                            ref nextNodeIdx);
                    }
                }

                if (canAttemptDiff)
                {
                    HashSet<string> seenPrevStructKeys = new HashSet<string>(StringComparer.Ordinal);
                    List<SnapshotOutputCandidate> diffCandidates = new List<SnapshotOutputCandidate>();
                    int addedCount = 0;
                    int changedCount = 0;
                    int removedCount = 0;

                    for (int i = 0; i < allNodes.Count; i++)
                    {
                        CollectedSnapshotNode cur = allNodes[i];
                        SnapshotBaselineNode prev;
                        if (baseline.ByStructKey.TryGetValue(cur.StructKey, out prev))
                        {
                            seenPrevStructKeys.Add(cur.StructKey);
                            if (IsSnapshotNodeModified(prev, cur))
                            {
                                changedCount++;
                                string line = "~" + FormatCompactNodeLine(
                                    cur.RefId,
                                    cur.Role,
                                    cur.Name,
                                    cur.AutoId,
                                    cur.Bounds,
                                    cur.Patterns,
                                    cur.IsEnabled,
                                    cur.IsOffscreen,
                                    cur.CurrentValue,
                                    opts.IncludePatterns,
                                    true,
                                    cur.ContextHint,
                                    winRc.Left,
                                    winRc.Top);
                                SnapshotOutputCandidate cand = new SnapshotOutputCandidate();
                                cand.Line = line;
                                cand.ByteCost = EstimateJsonStringByteCost(line);
                                cand.IsPriorityInteractive = cur.IsPriorityInteractive;
                                diffCandidates.Add(cand);
                            }
                        }
                        else
                        {
                            addedCount++;
                            string line = "+" + FormatCompactNodeLine(
                                cur.RefId,
                                cur.Role,
                                cur.Name,
                                cur.AutoId,
                                cur.Bounds,
                                cur.Patterns,
                                cur.IsEnabled,
                                cur.IsOffscreen,
                                cur.CurrentValue,
                                opts.IncludePatterns,
                                true,
                                cur.ContextHint,
                                winRc.Left,
                                winRc.Top);
                            SnapshotOutputCandidate cand = new SnapshotOutputCandidate();
                            cand.Line = line;
                            cand.ByteCost = EstimateJsonStringByteCost(line);
                            cand.IsPriorityInteractive = cur.IsPriorityInteractive;
                            diffCandidates.Add(cand);
                        }
                    }

                    for (int i = 0; i < baseline.Nodes.Count; i++)
                    {
                        SnapshotBaselineNode prev = baseline.Nodes[i];
                        if (!seenPrevStructKeys.Contains(prev.StructKey))
                        {
                            removedCount++;
                            string line = string.Format(
                                CultureInfo.InvariantCulture,
                                "-{0}|{1}|{2}",
                                prev.RefId,
                                SanitizePipe(prev.Role),
                                SanitizePipe(prev.Name));
                            SnapshotOutputCandidate cand = new SnapshotOutputCandidate();
                            cand.Line = line;
                            cand.ByteCost = EstimateJsonStringByteCost(line);
                            cand.IsPriorityInteractive = prev.IsPriorityInteractive;
                            diffCandidates.Add(cand);
                        }
                    }

                    changesCount = addedCount + changedCount + removedCount;
                    int maxCount = Math.Max(baseline.Nodes.Count, allNodes.Count);
                    bool thresholdExceeded = (allNodes.Count > 8) && (maxCount > 0) && ((double)changesCount > 0.35 * (double)maxCount);

                    if (!thresholdExceeded)
                    {
                        isDiff = true;
                        if (changesCount == 0)
                        {
                            outputNodes.Add("(no UI changes)");
                            returnedNodes = 0;
                            omittedNodes = 0;
                            truncated = false;
                        }
                        else
                        {
                            outputNodes = ApplyHardCapToCandidates(
                                diffCandidates,
                                nodesBudget,
                                opts.MaxNodes,
                                out returnedNodes,
                                out omittedNodes,
                                out truncated);
                        }
                    }
                    else
                    {
                        isDiff = false;
                        diffFallbackReason = "threshold_exceeded";
                    }
                }
                else if (opts.Diff && anyFilterActive)
                {
                    isDiff = false;
                    diffFallbackReason = "filter_active";
                }
                else if (opts.Diff && baseline == null)
                {
                    isDiff = false;
                    if (string.IsNullOrEmpty(diffFallbackReason))
                    {
                        diffFallbackReason = "no_baseline";
                    }
                }

                if (!isDiff)
                {
                    List<CollectedSnapshotNode> candidateNodes;
                    if (anyFilterActive)
                    {
                        List<CollectedSnapshotNode> filteredNodes = new List<CollectedSnapshotNode>();
                        for (int i = 0; i < allNodes.Count; i++)
                        {
                            if (MatchesSnapshotFilters(allNodes[i], opts))
                            {
                                filteredNodes.Add(allNodes[i]);
                            }
                        }

                        if (filteredNodes.Count == 0 && allNodes.Count > 0)
                        {
                            filterFallback = true;
                            filterFallbackReason = "0 matches for filter; returned full snapshot";
                            candidateNodes = allNodes;
                        }
                        else
                        {
                            candidateNodes = filteredNodes;
                        }
                    }
                    else
                    {
                        candidateNodes = allNodes;
                    }

                    List<SnapshotOutputCandidate> fullCandidates = new List<SnapshotOutputCandidate>(candidateNodes.Count);
                    for (int i = 0; i < candidateNodes.Count; i++)
                    {
                        CollectedSnapshotNode cur = candidateNodes[i];
                        string line = FormatCompactNodeLine(
                            cur.RefId,
                            cur.Role,
                            cur.Name,
                            cur.AutoId,
                            cur.Bounds,
                            cur.Patterns,
                            cur.IsEnabled,
                            cur.IsOffscreen,
                            cur.CurrentValue,
                            opts.IncludePatterns,
                            opts.Compact,
                            cur.ContextHint,
                            winRc.Left,
                            winRc.Top);
                        SnapshotOutputCandidate cand = new SnapshotOutputCandidate();
                        cand.Line = line;
                        cand.ByteCost = EstimateJsonStringByteCost(line);
                        cand.IsPriorityInteractive = cur.IsPriorityInteractive;
                        fullCandidates.Add(cand);
                    }

                    outputNodes = ApplyHardCapToCandidates(
                        fullCandidates,
                        nodesBudget,
                        opts.MaxNodes,
                        out returnedNodes,
                        out omittedNodes,
                        out truncated);
                    if ((!anyFilterActive || filterFallback) && walkTruncated && !truncated)
                    {
                        truncated = true;
                    }
                }

                // Store baseline on unfiltered snapshots, filter fallbacks, or when no baseline exists yet (uses full allNodes)
                if (!anyFilterActive || filterFallback || baseline == null)
                {
                    StoreSnapshotBaseline(targetHwnd, opts.ShellTarget, session.SnapshotId, allNodes);
                }

                int vpX, vpY, vpW, vpH;
                if (TryComputeViewportRect(allNodes, winRc.Right - winRc.Left, winRc.Bottom - winRc.Top, out vpX, out vpY, out vpW, out vpH))
                {
                    viewportRectStr = string.Format(CultureInfo.InvariantCulture, "{0},{1},{2},{3}", vpX, vpY, vpW, vpH);
                }
            }
            finally
            {
                ReleaseCollectedNodes(allNodes);
                UiaCom.SafeRelease(ref walker);
                UiaCom.SafeRelease(ref rootEl);
                UiaCom.SafeRelease(ref cacheReq);
            }

            string warning = null;
            if ((isMinimized || string.Equals(winClass, "ApplicationFrameWindow", StringComparison.OrdinalIgnoreCase) ||
                 procName.StartsWith("ApplicationFrameHost", StringComparison.OrdinalIgnoreCase)) &&
                totalNodes <= 2)
            {
                warning = "window_minimized_or_uwp_suspended";
            }

            sw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["snapshot_id"] = "s" + session.SnapshotId.ToString(CultureInfo.InvariantCulture);
            res["hwnd"] = FormatHwnd(targetHwnd);
            if (!string.IsNullOrEmpty(procName)) res["process_name"] = procName;
            if (!string.IsNullOrEmpty(winTitle)) res["title"] = winTitle;
            if (!string.IsNullOrEmpty(winClass)) res["class_name"] = winClass;
            res["window_bounds"] = BuildBoundsDict(winRc);
            res["coords"] = "window_relative";
            if (!string.IsNullOrEmpty(viewportRectStr))
            {
                res["viewport_rect"] = viewportRectStr;
            }
            if (isMinimized) res["is_minimized"] = true;
            if (autoUnminimized) res["auto_unminimized"] = true;
            res["truncated"] = truncated;
            res["returned_nodes"] = returnedNodes;
            res["total_nodes"] = totalNodes;
            res["omitted_nodes"] = omittedNodes;
            res["is_diff"] = isDiff;
            if (isDiff)
            {
                res["changes_count"] = changesCount;
            }
            if (!string.IsNullOrEmpty(diffFallbackReason))
            {
                res["diff_fallback_reason"] = diffFallbackReason;
            }
            if (filterFallback)
            {
                res["filter_fallback"] = true;
                res["filter_fallback_reason"] = filterFallbackReason;
            }
            if (!string.IsNullOrEmpty(warning)) res["warning"] = warning;
            res["node_count"] = returnedNodes;
            long winArea = (long)Math.Max(1, winRc.Right - winRc.Left) * (long)Math.Max(1, winRc.Bottom - winRc.Top);
            double opaqueCoverage = (winArea > 0 && maxOpaqueCanvasArea > 0)
                ? ((double)maxOpaqueCanvasArea / (double)winArea)
                : 0.0;
            bool emitOpaqueCanvas = hasOpaqueCanvas &&
                (interactiveCount < 6 || (opaqueCoverage >= 0.35 && totalNodes < 25));

            if (!isDiff && totalNodes == 0)
            {
                res["recovery_hint"] = "Albero UIA vuoto (possibile canvas GPU/legacy/remote): usa cu_inspect(mode:'ocr') o cu_screenshot.";
            }
            else if (!isDiff && emitOpaqueCanvas)
            {
                res["has_opaque_canvas"] = true;
                res["hint"] = "Canvas senza figli UIA interni: usa cu_inspect(mode:'ocr') per ottenere testo+centri (cx,cy), poi combina in 1 solo cu_run le coordinate cx,cy con i ref_id UIA (@s1:btn_*) gia presenti nello snapshot (oppure cu_screenshot(crop) solo per icone/grafica).";
            }
            res["schema"] = isDiff
                ? "+/-/~ ref|role|name|rect|act|val"
                : (opts.Compact ? "ref|role|name|rect|act|val" : "ref|role|name|aid|rect|act|val");
            res["nodes"] = outputNodes;

            AttachBlockingModalWarning(res, targetHwnd);
            AttachAntiHallucinationTelemetry(res, "UIA_ControlViewWalker", sw.ElapsedMilliseconds, targetHwnd, before);
            return res;
        }

        private static bool IsViewportContentRole(string role)
        {
            if (string.IsNullOrEmpty(role)) return false;
            return string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Image", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Group", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Edit", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase);
        }

        private static bool TryComputeViewportRect(
            List<CollectedSnapshotNode> allNodes,
            int winW,
            int winH,
            out int rx,
            out int ry,
            out int rw,
            out int rh)
        {
            rx = 0;
            ry = 0;
            rw = 0;
            rh = 0;
            if (allNodes == null || allNodes.Count == 0 || winW < 100 || winH < 100)
            {
                return false;
            }

            long winArea = (long)winW * (long)winH;
            long minArea = winArea / 4L; // > 25% of total window area

            // Collect non-offscreen interactive nodes (excluding full-window containers) for overlap checks
            List<int> interactiveIndices = new List<int>();
            for (int i = 0; i < allNodes.Count; i++)
            {
                CollectedSnapshotNode n = allNodes[i];
                if (n == null || n.IsOffscreen || n.Width <= 0 || n.Height <= 0) continue;
                if (string.Equals(n.Role, "Window", StringComparison.OrdinalIgnoreCase)) continue;
                if (!n.IsInteractiveStrict && !n.IsPriorityInteractive) continue;
                interactiveIndices.Add(i);
            }

            // Strategy 1: Largest UIA content container node (> 25% window area) with no interior interactive children
            long bestNodeArea = 0L;
            int bestNodeX = 0, bestNodeY = 0, bestNodeW = 0, bestNodeH = 0;
            const int edgeInset = 18;

            for (int i = 0; i < allNodes.Count; i++)
            {
                CollectedSnapshotNode n = allNodes[i];
                if (n == null || n.IsOffscreen || n.Width < 80 || n.Height < 80) continue;
                if (!IsViewportContentRole(n.Role)) continue;

                int cx1 = Math.Max(0, n.RelLeft);
                int cy1 = Math.Max(0, n.RelTop);
                int cx2 = Math.Min(winW, n.RelLeft + n.Width);
                int cy2 = Math.Min(winH, n.RelTop + n.Height);
                int cw = cx2 - cx1;
                int ch = cy2 - cy1;
                if (cw < 80 || ch < 80) continue;
                long area = (long)cw * (long)ch;
                if (area <= minArea || area <= bestNodeArea) continue;

                int innerX1 = cx1 + edgeInset;
                int innerY1 = cy1 + edgeInset;
                int innerX2 = cx2 - edgeInset;
                int innerY2 = cy2 - edgeInset;
                if (innerX2 <= innerX1 || innerY2 <= innerY1) continue;

                bool hasInteriorInteractive = false;
                for (int k = 0; k < interactiveIndices.Count; k++)
                {
                    int idx = interactiveIndices[k];
                    if (idx == i) continue;
                    CollectedSnapshotNode inter = allNodes[idx];
                    // Ignore container-sized interactive nodes that enclose or match this candidate
                    if (inter.Width >= cw && inter.Height >= ch) continue;
                    int icx = inter.RelLeft + (inter.Width / 2);
                    int icy = inter.RelTop + (inter.Height / 2);
                    if (icx > innerX1 && icx < innerX2 && icy > innerY1 && icy < innerY2)
                    {
                        hasInteriorInteractive = true;
                        break;
                    }
                }

                if (!hasInteriorInteractive)
                {
                    bestNodeArea = area;
                    bestNodeX = cx1;
                    bestNodeY = cy1;
                    bestNodeW = cw;
                    bestNodeH = ch;
                }
            }

            if (bestNodeArea > minArea)
            {
                rx = bestNodeX;
                ry = bestNodeY;
                rw = bestNodeW;
                rh = bestNodeH;
                return true;
            }

            // Strategy 2: Residual client area after stripping top/bottom/left/right interactive chrome bands
            if (interactiveIndices.Count == 0)
            {
                return false;
            }

            int resLeft = 0;
            int resTop = 0;
            int resRight = winW;
            int resBottom = winH;

            int topBandMaxY = (int)(winH * 0.45);
            int topMaxH = (int)(winH * 0.25);
            int bottomBandMinY = (int)(winH * 0.80);
            int bottomMaxH = (int)(winH * 0.15);
            int leftBandMaxX = (int)(winW * 0.30);
            int leftMaxW = (int)(winW * 0.25);
            int rightBandMinX = (int)(winW * 0.70);
            int rightMaxW = (int)(winW * 0.25);

            for (int k = 0; k < interactiveIndices.Count; k++)
            {
                CollectedSnapshotNode inter = allNodes[interactiveIndices[k]];
                int l = Math.Max(0, inter.RelLeft);
                int t = Math.Max(0, inter.RelTop);
                int r = Math.Min(winW, inter.RelLeft + inter.Width);
                int b = Math.Min(winH, inter.RelTop + inter.Height);
                int w = r - l;
                int h = b - t;
                if (w <= 0 || h <= 0) continue;

                if (b <= topBandMaxY && h <= topMaxH && b > resTop)
                {
                    resTop = b;
                }
                else if (t >= bottomBandMinY && h <= bottomMaxH && t < resBottom)
                {
                    resBottom = t;
                }
                else if (r <= leftBandMaxX && w <= leftMaxW && r > resLeft)
                {
                    resLeft = r;
                }
                else if (l >= rightBandMinX && w <= rightMaxW && l < resRight)
                {
                    resRight = l;
                }
            }

            int resW = resRight - resLeft;
            int resH = resBottom - resTop;
            if (resW < 80 || resH < 80)
            {
                return false;
            }

            long resArea = (long)resW * (long)resH;
            if (resArea <= minArea)
            {
                return false;
            }

            int rInnerX1 = resLeft + edgeInset;
            int rInnerY1 = resTop + edgeInset;
            int rInnerX2 = resRight - edgeInset;
            int rInnerY2 = resBottom - edgeInset;
            if (rInnerX2 <= rInnerX1 || rInnerY2 <= rInnerY1)
            {
                return false;
            }

            for (int k = 0; k < interactiveIndices.Count; k++)
            {
                CollectedSnapshotNode inter = allNodes[interactiveIndices[k]];
                if (inter.Width >= resW && inter.Height >= resH) continue;
                int icx = inter.RelLeft + (inter.Width / 2);
                int icy = inter.RelTop + (inter.Height / 2);
                if (icx > rInnerX1 && icx < rInnerX2 && icy > rInnerY1 && icy < rInnerY2)
                {
                    return false;
                }
            }

            rx = resLeft;
            ry = resTop;
            rw = resW;
            rh = resH;
            return true;
        }

        private static string BuildActString(List<string> patterns, bool isEnabled, bool isOffscreen, bool includePatterns)
        {
            List<string> actParts = new List<string>();
            if (includePatterns && patterns != null && patterns.Count > 0)
            {
                bool hasNonMsaa = false;
                for (int i = 0; i < patterns.Count; i++)
                {
                    if (!string.Equals(patterns[i], "LegacyMSAA", StringComparison.OrdinalIgnoreCase))
                    {
                        hasNonMsaa = true;
                        break;
                    }
                }
                for (int i = 0; i < patterns.Count; i++)
                {
                    string pat = patterns[i];
                    if (string.Equals(pat, "LegacyMSAA", StringComparison.OrdinalIgnoreCase))
                    {
                        if (!hasNonMsaa) actParts.Add("MSAA");
                    }
                    else
                    {
                        actParts.Add(pat);
                    }
                }
            }
            if (!isEnabled) actParts.Add("[disabled]");
            if (isOffscreen) actParts.Add("[offscreen]");
            return string.Join(",", actParts.ToArray());
        }

        private static string FormatCompactNodeLine(
            string refId,
            string role,
            string name,
            string autoId,
            NativeMethods.RECT bounds,
            List<string> patterns,
            bool isEnabled,
            bool isOffscreen,
            string currentValue,
            bool includePatterns,
            bool compact,
            string contextHint = null,
            int winLeft = 0,
            int winTop = 0)
        {
            string rClean = SanitizePipe(role);
            string nClean = SanitizePipe(name);
            string vClean = SanitizePipe(currentValue);
            string ctxClean = SanitizePipe(contextHint).Trim();

            int maxNameLen = compact ? 240 : 400;
            if (nClean.Length > maxNameLen)
            {
                nClean = nClean.Substring(0, maxNameLen - 3) + "...";
            }

            if (ctxClean.Length > 0)
            {
                nClean = nClean.Length > 0
                    ? (nClean + " [ctx: " + ctxClean + "]")
                    : ("[ctx: " + ctxClean + "]");
            }

            int maxValLen = compact ? 120 : 400;
            if (vClean.Length > maxValLen)
            {
                vClean = vClean.Substring(0, maxValLen - 3) + "...";
            }

            string aClean = compact ? "" : SanitizePipe(autoId);
            int relLeft = bounds.Left - winLeft;
            int relTop = bounds.Top - winTop;
            int w = bounds.Right - bounds.Left;
            int h = bounds.Bottom - bounds.Top;
            string rectStr = string.Format(CultureInfo.InvariantCulture, "{0},{1},{2},{3}", relLeft, relTop, w, h);

            string actStr = BuildActString(patterns, isEnabled, isOffscreen, includePatterns);

            string head = compact
                ? (refId + "|" + rClean + "|" + nClean + "|" + rectStr)
                : (refId + "|" + rClean + "|" + nClean + "|" + aClean + "|" + rectStr);
            if (vClean.Length > 0)
            {
                return head + "|" + actStr + "|" + vClean;
            }
            if (actStr.Length > 0)
            {
                return head + "|" + actStr;
            }
            return head;
        }

        private static string TruncateContextPart(string s, int maxLen)
        {
            if (string.IsNullOrEmpty(s)) return "";
            string clean = SanitizePipe(s).Trim();
            if (clean.Length <= maxLen) return clean;
            return clean.Substring(0, maxLen).TrimEnd() + "...";
        }

        private static string BuildLightweightControlContext(
            IntPtr el,
            string name,
            string currentValue,
            string containerContext)
        {
            string nTrim = (name ?? "").Trim();
            string vTrim = (currentValue ?? "").Trim();
            List<string> parts = new List<string>(2);

            string labeledBy = TruncateContextPart(UiaCom.GetElementLabeledByName(el), 40);
            if (labeledBy.Length > 0 &&
                !string.Equals(labeledBy, nTrim, StringComparison.OrdinalIgnoreCase) &&
                !string.Equals(labeledBy, vTrim, StringComparison.OrdinalIgnoreCase))
            {
                parts.Add(labeledBy);
            }

            string helpText = TruncateContextPart(UiaCom.GetElementHelpText(el), 48);
            if (helpText.Length > 0 &&
                !string.Equals(helpText, nTrim, StringComparison.OrdinalIgnoreCase) &&
                !string.Equals(helpText, vTrim, StringComparison.OrdinalIgnoreCase) &&
                (parts.Count == 0 || !string.Equals(helpText, parts[0], StringComparison.OrdinalIgnoreCase)))
            {
                parts.Add(helpText);
            }

            if (parts.Count < 2 && !string.IsNullOrEmpty(containerContext))
            {
                string cont = TruncateContextPart(containerContext, 36);
                if (cont.Length > 0 &&
                    !string.Equals(cont, nTrim, StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(cont, vTrim, StringComparison.OrdinalIgnoreCase) &&
                    (parts.Count == 0 || !string.Equals(cont, parts[0], StringComparison.OrdinalIgnoreCase)))
                {
                    parts.Add(cont);
                }
            }

            if (parts.Count == 0) return null;
            return string.Join(" / ", parts.ToArray());
        }

        private void TraverseUiaTree(
            IntPtr walker,
            IntPtr currentEl,
            IntPtr windowHwnd,
            SnapshotSession session,
            int depth,
            int maxDepth,
            int maxNodes,
            bool onlyInteractive,
            bool includePatterns,
            bool compact,
            HashSet<string> filterTypes,
            string containerContext,
            ref int nextNodeIdx,
            ref bool truncated,
            ref bool hasOpaqueCanvas,
            List<string> outputNodes,
            bool isFindMode = false,
            string findName = null,
            string findAutoId = null,
            string findType = null,
            string findContains = null,
            int winLeft = 0,
            int winTop = 0,
            int wrapperBudget = 6)
        {
            if (currentEl == IntPtr.Zero || depth > maxDepth)
            {
                return;
            }
            if (outputNodes.Count >= maxNodes)
            {
                truncated = true;
                return;
            }

            int ct = UiaCom.GetElementControlType(currentEl);
            string role = UiaCom.ControlTypeIdToRole(ct);
            string name = UiaCom.GetElementName(currentEl);
            string autoId = UiaCom.GetElementAutomationId(currentEl);
            string className = UiaCom.GetElementClassName(currentEl);
            IntPtr nativeHwnd = UiaCom.GetElementNativeHwnd(currentEl);
            bool isEnabled = UiaCom.GetElementIsEnabled(currentEl);
            bool isOffscreen = UiaCom.GetElementIsOffscreen(currentEl);
            NativeMethods.RECT bounds = UiaCom.GetElementBounds(currentEl);
            int w = bounds.Right - bounds.Left;
            int h = bounds.Bottom - bounds.Top;

            string currentValue = null;
            List<string> patterns = InspectElementPatterns(currentEl, ct, name, includePatterns || onlyInteractive, out currentValue);

            bool matchesType = (filterTypes == null || filterTypes.Count == 0 || filterTypes.Contains(role));
            bool hasInteractiveUiaPattern = false;
            for (int pi = 0; pi < patterns.Count; pi++)
            {
                if (!string.Equals(patterns[pi], "LegacyMSAA", StringComparison.OrdinalIgnoreCase))
                {
                    hasInteractiveUiaPattern = true;
                    break;
                }
            }
            bool isSmartDisplayNode =
                (role == "Text" || role == "Edit" || role == "Document" || role == "StatusBar") &&
                ((autoId != null && autoId.Length > 0) || (currentValue != null && currentValue.Length > 0));
            bool hasMeaningfulIdentity =
                !string.IsNullOrWhiteSpace(name) ||
                !string.IsNullOrWhiteSpace(autoId) ||
                string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase);
            bool isVisibleCustomContainer =
                (string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase)) &&
                w > 10 && h > 10 && !isOffscreen && hasMeaningfulIdentity;
            bool isInteractive = hasInteractiveUiaPattern || UiaCom.GetElementIsKeyboardFocusable(currentEl) || isSmartDisplayNode || isVisibleCustomContainer;

            bool isSeparator = string.Equals(role, "Separator", StringComparison.OrdinalIgnoreCase);
            bool isDecorativeImage =
                !isFindMode &&
                string.Equals(role, "Image", StringComparison.OrdinalIgnoreCase) &&
                !hasInteractiveUiaPattern &&
                !UiaCom.GetElementIsKeyboardFocusable(currentEl) &&
                (filterTypes == null || filterTypes.Count == 0);
            bool isDisabledEmpty = !isEnabled && string.IsNullOrEmpty(currentValue);
            bool skipOnlyInteractive = isOffscreen || w <= 0 || h <= 0 || isSeparator || isDisabledEmpty || isDecorativeImage;

            bool findMatch = true;
            if (isFindMode)
            {
                if (!string.IsNullOrEmpty(findType) && !string.Equals(role, findType, StringComparison.OrdinalIgnoreCase))
                {
                    findMatch = false;
                }
                if (findMatch && !string.IsNullOrEmpty(findAutoId) && !string.Equals(autoId, findAutoId, StringComparison.OrdinalIgnoreCase))
                {
                    findMatch = false;
                }
                if (findMatch && !string.IsNullOrEmpty(findName))
                {
                    string safeName = name ?? "";
                    if (!string.Equals(safeName, findName, StringComparison.OrdinalIgnoreCase) &&
                        safeName.IndexOf(findName, StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        findMatch = false;
                    }
                }
                if (findMatch && !string.IsNullOrEmpty(findContains))
                {
                    if (!MatchesFindContains(findContains, name, autoId, className, currentValue))
                    {
                        findMatch = false;
                    }
                }
            }

            bool shouldInclude = !isDecorativeImage && matchesType && findMatch && (!onlyInteractive || (isInteractive && !skipOnlyInteractive));

            if (shouldInclude)
            {
                string contextHint = null;
                bool isContextRole =
                    string.Equals(role, "Edit", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "ComboBox", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "List", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase);
                if (isInteractive && isContextRole)
                {
                    bool emptyAid = string.IsNullOrWhiteSpace(autoId);
                    bool emptyName = string.IsNullOrWhiteSpace(name);
                    bool nameEqualsVal = !emptyName && !string.IsNullOrEmpty(currentValue) &&
                        string.Equals(name.Trim(), currentValue.Trim(), StringComparison.OrdinalIgnoreCase);
                    if (emptyAid || emptyName || nameEqualsVal)
                    {
                        contextHint = BuildLightweightControlContext(currentEl, name, currentValue, containerContext);
                    }
                }

                string refId = RegisterElementInSession(session, currentEl, windowHwnd, nativeHwnd, role, name, autoId, className, ref nextNodeIdx);
                outputNodes.Add(FormatCompactNodeLine(
                    refId,
                    role,
                    name,
                    autoId,
                    bounds,
                    patterns,
                    isEnabled,
                    isOffscreen,
                    currentValue,
                    includePatterns,
                    compact,
                    contextHint,
                    winLeft,
                    winTop));
            }

            bool isOpaqueCanvasCandidate =
                !isFindMode &&
                !hasOpaqueCanvas &&
                !isOffscreen &&
                w > 120 &&
                h > 120 &&
                (string.Equals(role, "Table", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase));

            bool isAnonymousWrapper =
                !isFindMode &&
                depth > 0 &&
                wrapperBudget > 0 &&
                !isOffscreen &&
                ((string.IsNullOrWhiteSpace(name) &&
                  (string.Equals(role, "List", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Group", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "Custom", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "ToolBar", StringComparison.OrdinalIgnoreCase))) ||
                 (depth >= maxDepth &&
                  (string.Equals(role, "List", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(role, "ToolBar", StringComparison.OrdinalIgnoreCase))));

            if ((depth >= maxDepth && !isAnonymousWrapper) || outputNodes.Count >= maxNodes)
            {
                if (outputNodes.Count >= maxNodes)
                {
                    truncated = true;
                }
                if (isOpaqueCanvasCandidate && walker != IntPtr.Zero)
                {
                    IntPtr probeChild = UiaCom.WalkerGetFirstChild(walker, currentEl);
                    if (probeChild == IntPtr.Zero)
                    {
                        hasOpaqueCanvas = true;
                    }
                    else
                    {
                        UiaCom.SafeRelease(ref probeChild);
                    }
                }
                return;
            }

            int nextDepth = isAnonymousWrapper ? depth : (depth + 1);
            int nextWrapperBudget = isAnonymousWrapper ? (wrapperBudget - 1) : wrapperBudget;

            string childContainerContext = containerContext;
            if (depth > 0 && !string.IsNullOrEmpty(name))
            {
                if (string.Equals(role, "ToolBar", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Group", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Pane", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "MenuBar", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(role, "Menu", StringComparison.OrdinalIgnoreCase))
                {
                    string trimmedCont = name.Trim();
                    if (trimmedCont.Length > 0)
                    {
                        childContainerContext = trimmedCont;
                    }
                }
            }

            IntPtr child = UiaCom.WalkerGetFirstChild(walker, currentEl);
            if (child == IntPtr.Zero && isOpaqueCanvasCandidate)
            {
                hasOpaqueCanvas = true;
            }
            while (child != IntPtr.Zero)
            {
                if (outputNodes.Count >= maxNodes)
                {
                    truncated = true;
                    UiaCom.SafeRelease(ref child);
                    break;
                }
                IntPtr nextSibling = UiaCom.WalkerGetNextSibling(walker, child);
                try
                {
                    TraverseUiaTree(
                        walker,
                        child,
                        windowHwnd,
                        session,
                        nextDepth,
                        maxDepth,
                        maxNodes,
                        onlyInteractive,
                        includePatterns,
                        compact,
                        filterTypes,
                        childContainerContext,
                        ref nextNodeIdx,
                        ref truncated,
                        ref hasOpaqueCanvas,
                        outputNodes,
                        isFindMode,
                        findName,
                        findAutoId,
                        findType,
                        findContains,
                        winLeft,
                        winTop,
                        nextWrapperBudget);
                }
                finally
                {
                    UiaCom.SafeRelease(ref child);
                }
                child = nextSibling;
            }
            if (child != IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref child);
            }
        }

        private List<string> InspectElementPatterns(IntPtr el, int controlTypeId, string name, bool includePatterns, out string extractedValue)
        {
            extractedValue = null;
            List<string> list = new List<string>();
            if (!includePatterns)
            {
                return list;
            }

            UiaCom.PatternMask mask = UiaCom.GetAllowedPatternMask(controlTypeId, name);
            if (mask == UiaCom.PatternMask.None)
            {
                return list;
            }

            IntPtr pat = IntPtr.Zero;

            if ((mask & UiaCom.PatternMask.Invoke) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_InvokePatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("Invoke");
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.Value) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ValuePatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("Value");
                    IntPtr bstrVal = IntPtr.Zero;
                    int hr = UiaCom.GetVtableDelegate<UiaCom.GetPtrDelegate>(pat, 4)(pat, out bstrVal);
                    if (hr == 0 && bstrVal != IntPtr.Zero)
                    {
                        extractedValue = UiaCom.ReadBstrAndFree(bstrVal);
                    }
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.Toggle) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_TogglePatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("Toggle");
                    int toggleState = 0;
                    if (UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 4)(pat, out toggleState) == 0 && extractedValue == null)
                    {
                        extractedValue = toggleState == 1 ? "On" : (toggleState == 0 ? "Off" : "Indeterminate");
                    }
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.SelectionItem) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_SelectionItemPatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("SelectionItem");
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.ExpandCollapse) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ExpandCollapsePatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("ExpandCollapse");
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.Grid) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_GridPatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("Grid");
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.Table) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_TablePatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("Table");
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if ((mask & UiaCom.PatternMask.Scroll) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ScrollPatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("Scroll");
                    UiaCom.SafeRelease(ref pat);
                }
            }

            if (extractedValue == null && (mask & UiaCom.PatternMask.LegacyMSAA) != 0)
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_LegacyIAccessiblePatternId);
                if (pat != IntPtr.Zero)
                {
                    list.Add("LegacyMSAA");
                    IntPtr bstrMsaaVal = IntPtr.Zero;
                    int hr = UiaCom.GetVtableDelegate<UiaCom.GetPtrDelegate>(pat, 8)(pat, out bstrMsaaVal);
                    if (hr == 0 && bstrMsaaVal != IntPtr.Zero)
                    {
                        string mv = UiaCom.ReadBstrAndFree(bstrMsaaVal);
                        if (mv.Length > 0)
                        {
                            extractedValue = mv;
                        }
                    }
                    UiaCom.SafeRelease(ref pat);
                }
            }

            return list;
        }

        // ====================================================================
        // 3. cu_find / bg_find
        // ====================================================================
        private Dictionary<string, object> HandleFind(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            bool excludeHarness = GetExcludeHarnessParam(p, true);
            string wantRefId = GetStepOrReqRefId(p);
            string parentRefId = NormalizeRefId(GetStringParam(p, "parent_ref", GetStringParam(p, "parent_ref_id", "")).Trim());

            IntPtr targetHwnd = ResolveWindowHwnd(p);
            if (targetHwnd == IntPtr.Zero && wantRefId.Length > 0)
            {
                targetHwnd = ResolveHwndFromRefId(wantRefId);
            }
            if (targetHwnd == IntPtr.Zero && parentRefId.Length > 0)
            {
                targetHwnd = ResolveHwndFromRefId(parentRefId);
            }
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return BuildWindowNotFoundResult("cu_find", targetHwnd);
            }
            if (excludeHarness && IsWindowAntigravity(targetHwnd))
            {
                throw new InvalidOperationException("Target window belongs to Antigravity.exe (blocked by exclude_harness=true). Pass exclude_harness=false to override.");
            }

            FocusTelemetryState before = CaptureTelemetryState(targetHwnd);
            bool autoUnminimized = EnsureWindowUnminimized(targetHwnd, p);
            NativeMethods.RECT winRc;
            if (!NativeMethods.GetWindowRect(targetHwnd, out winRc))
            {
                winRc = new NativeMethods.RECT();
            }

            string wantName = GetStringParam(p, "name", "").Trim();
            string wantAutoId = GetStringParam(p, "automation_id", "").Trim();
            string wantType = GetStringParam(p, "control_type", "").Trim();
            string wantContains = GetStringParam(p, "contains", "").Trim();
            if (wantContains.Length == 0)
            {
                wantContains = GetStringParam(
                    p,
                    "name_contains",
                    GetStringParam(p, "query", GetStringParam(p, "text", GetStringParam(p, "filter_text", "")))).Trim();
            }
            int maxResults = GetIntParam(p, "max_results", 50);
            int maxDepth = GetIntParam(p, "max_depth", 12);
            bool compact = GetBoolParam(p, "compact", false);
            bool onlyInteractive = GetBoolParam(p, "only_interactive", false);

            SnapshotSession session = GetOrCreateActiveSession(targetHwnd);
            int nextIdx = session.Entries.Count + 1;
            List<string> matches = new List<string>();
            string methodUsed = "UIA_FindAllSubtree";
            string findWarning = null;

            if (wantRefId.Length > 0)
            {
                methodUsed = "UIA_RefId_Lookup";
                CachedElementEntry refCached;
                if (TryResolveRefEntry(wantRefId, targetHwnd, out refCached) && refCached != null && refCached.ElementPtr != IntPtr.Zero)
                {
                    IntPtr el = refCached.ElementPtr;
                    int ct = UiaCom.GetElementControlType(el);
                    string role = UiaCom.ControlTypeIdToRole(ct);
                    if (ct == 0 && !string.IsNullOrEmpty(refCached.Role))
                    {
                        role = refCached.Role;
                    }
                    string autoId = UiaCom.GetElementAutomationId(el);
                    string name = UiaCom.GetElementName(el);
                    string className = UiaCom.GetElementClassName(el);
                    string currentVal = null;
                    List<string> patterns = InspectElementPatterns(el, ct, name, true, out currentVal);
                    bool isEnabled = UiaCom.GetElementIsEnabled(el);
                    bool isOffscreen = UiaCom.GetElementIsOffscreen(el);
                    NativeMethods.RECT bounds = UiaCom.GetElementBounds(el);
                    string effectiveRef = !string.IsNullOrEmpty(refCached.RefId) ? refCached.RefId : wantRefId;

                    matches.Add(FormatCompactNodeLine(
                        effectiveRef,
                        role,
                        name,
                        autoId,
                        bounds,
                        patterns,
                        isEnabled,
                        isOffscreen,
                        currentVal,
                        true,
                        compact,
                        null,
                        winRc.Left,
                        winRc.Top));
                }
                else
                {
                    findWarning = "ref_id_not_found";
                }
            }
            else if (parentRefId.Length > 0)
            {
                methodUsed = "UIA_TraverseUiaTree_ParentRef";
                CachedElementEntry parentCached;
                if (TryResolveRefEntry(parentRefId, targetHwnd, out parentCached) && parentCached != null && parentCached.ElementPtr != IntPtr.Zero)
                {
                    IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
                    bool truncated = false;
                    bool unusedOpaqueCanvas = false;
                    try
                    {
                        TraverseUiaTree(
                            walker,
                            parentCached.ElementPtr,
                            targetHwnd,
                            session,
                            0,
                            maxDepth,
                            maxResults,
                            onlyInteractive,
                            true,
                            compact,
                            null,
                            "",
                            ref nextIdx,
                            ref truncated,
                            ref unusedOpaqueCanvas,
                            matches,
                            true,
                            wantName,
                            wantAutoId,
                            wantType,
                            wantContains,
                            winRc.Left,
                            winRc.Top);
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref walker);
                    }
                }
                else
                {
                    findWarning = "parent_ref_not_found";
                }
            }
            else
            {
                IntPtr rootEl = UiaCom.ElementFromHandle(_uia2, targetHwnd);
                if (rootEl == IntPtr.Zero)
                {
                    rootEl = TryResolveUiaRootViaDesktopPidFallback(targetHwnd, IntPtr.Zero);
                }
                if (rootEl == IntPtr.Zero)
                {
                    throw new InvalidOperationException("ElementFromHandle failed for HWND " + FormatHwnd(targetHwnd));
                }

                IntPtr trueCond = UiaCom.CreateTrueCondition(_uia2);
                IntPtr arr = IntPtr.Zero;

                try
                {
                    arr = UiaCom.ElementFindAll(rootEl, UiaCom.TreeScope_Subtree, trueCond);
                    int len = UiaCom.GetArrayLength(arr);
                    for (int i = 0; i < len && matches.Count < maxResults; i++)
                    {
                        IntPtr el = UiaCom.GetArrayElement(arr, i);
                        if (el == IntPtr.Zero) continue;
                        try
                        {
                            int ct = UiaCom.GetElementControlType(el);
                            string role = UiaCom.ControlTypeIdToRole(ct);
                            if (wantType.Length > 0 && !string.Equals(role, wantType, StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }

                            string autoId = UiaCom.GetElementAutomationId(el) ?? "";
                            if (wantAutoId.Length > 0 && !string.Equals(autoId, wantAutoId, StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }

                            string name = UiaCom.GetElementName(el) ?? "";
                            if (wantName.Length > 0 &&
                                !string.Equals(name, wantName, StringComparison.OrdinalIgnoreCase) &&
                                name.IndexOf(wantName, StringComparison.OrdinalIgnoreCase) < 0 &&
                                !MatchesCascadeSingleTerm(name, wantName))
                            {
                                continue;
                            }

                            string className = UiaCom.GetElementClassName(el) ?? "";
                            string currentVal = null;
                            List<string> patterns = InspectElementPatterns(el, ct, name, true, out currentVal);

                            if (wantContains.Length > 0)
                            {
                                if (!MatchesFindContains(wantContains, name, autoId, className, currentVal)) continue;
                            }

                            IntPtr nativeHwnd = UiaCom.GetElementNativeHwnd(el);
                            bool isEnabled = UiaCom.GetElementIsEnabled(el);
                            bool isOffscreen = UiaCom.GetElementIsOffscreen(el);
                            NativeMethods.RECT bounds = UiaCom.GetElementBounds(el);
                            string refId = RegisterElementInSession(session, el, targetHwnd, nativeHwnd, role, name, autoId, className, ref nextIdx);

                            matches.Add(FormatCompactNodeLine(
                                refId,
                                role,
                                name,
                                autoId,
                                bounds,
                                patterns,
                                isEnabled,
                                isOffscreen,
                                currentVal,
                                true,
                                compact,
                                null,
                                winRc.Left,
                                winRc.Top));
                        }
                        finally
                        {
                            UiaCom.SafeRelease(ref el);
                        }
                    }
                }
                finally
                {
                    UiaCom.SafeRelease(ref arr);
                    UiaCom.SafeRelease(ref trueCond);
                    UiaCom.SafeRelease(ref rootEl);
                }
            }

            sw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["hwnd"] = FormatHwnd(targetHwnd);
            res["window_bounds"] = BuildBoundsDict(winRc);
            res["coords"] = "window_relative";
            if (autoUnminimized)
            {
                res["auto_unminimized"] = true;
            }
            if (!string.IsNullOrEmpty(findWarning))
            {
                res["warning"] = findWarning;
            }
            res["count"] = matches.Count;
            res["schema"] = compact ? "ref|role|name|rect|act|val" : "ref|role|name|aid|rect|act|val";
            res["matches"] = matches;
            AttachAntiHallucinationTelemetry(res, methodUsed, sw.ElapsedMilliseconds, targetHwnd, before);
            return res;
        }



        // ====================================================================
        // 5. cu_grid_get / bg_grid_get
        // ====================================================================
        private Dictionary<string, object> HandleGridGet(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            IntPtr explicitWindowHwnd = ResolveWindowHwnd(p);
            IntPtr targetWindowHwnd = IntPtr.Zero;
            IntPtr gridEl = IntPtr.Zero;
            bool releaseEl = false;
            bool autoUnminimized = false;
            FocusTelemetryState before = null;

            string refId = GetStepOrReqRefId(p);
            CachedElementEntry cached;
            if (refId.Length > 0 && TryResolveRefEntry(refId, explicitWindowHwnd, out cached) && cached.ElementPtr != IntPtr.Zero)
            {
                gridEl = cached.ElementPtr;
                targetWindowHwnd = cached.WindowHwnd;
                before = CaptureTelemetryState(targetWindowHwnd);
                autoUnminimized = EnsureWindowUnminimized(targetWindowHwnd, p);
            }
            else
            {
                targetWindowHwnd = explicitWindowHwnd;
                if (targetWindowHwnd == IntPtr.Zero && refId.Length > 0)
                {
                    targetWindowHwnd = ResolveHwndFromRefId(refId);
                }
                if (targetWindowHwnd == IntPtr.Zero)
                {
                    return BuildWindowNotFoundResult("cu_grid_get", targetWindowHwnd);
                }
                before = CaptureTelemetryState(targetWindowHwnd);
                autoUnminimized = EnsureWindowUnminimized(targetWindowHwnd, p);
                gridEl = FindSingleElementBySelectors(targetWindowHwnd, p);
                if (gridEl == IntPtr.Zero)
                {
                    throw new InvalidOperationException("Grid/Table element not found.");
                }
                releaseEl = true;
            }

            int specificRow = GetIntParam(p, "row", -1);
            int specificCol = GetIntParam(p, "col", -1);
            int startRow = GetIntParam(p, "start_row", 0);
            int maxRows = GetIntParam(p, "max_rows", 25);
            int maxCols = GetIntParam(p, "max_cols", 20);

            Dictionary<string, object> res = new Dictionary<string, object>();
            string methodUsed = "None";

            try
            {
                List<string> colHeaders = ExtractTableColumnHeaders(gridEl);
                if (colHeaders.Count > 0)
                {
                    res["column_headers"] = colHeaders;
                }

                IntPtr gridPat = UiaCom.ElementGetPattern(gridEl, UiaCom.UIA_GridPatternId);
                if (gridPat != IntPtr.Zero)
                {
                    try
                    {
                        int rowCount = 0;
                        int colCount = 0;
                        UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(gridPat, 4)(gridPat, out rowCount);
                        UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(gridPat, 5)(gridPat, out colCount);

                        res["row_count"] = rowCount;
                        res["column_count"] = colCount;
                        methodUsed = "UIA_GridPattern";

                        if (specificRow >= 0 && specificCol >= 0)
                        {
                            res["cell"] = ReadGridCell(gridPat, specificRow, specificCol);
                        }
                        else
                        {
                            int rStart = specificRow >= 0 ? specificRow : startRow;
                            int rEnd = specificRow >= 0 ? (specificRow + 1) : Math.Min(rowCount, rStart + maxRows);
                            int cEnd = Math.Min(colCount, maxCols);

                            List<string> rows = new List<string>();
                            for (int r = rStart; r < rEnd; r++)
                            {
                                List<string> cells = new List<string>();
                                for (int c = 0; c < cEnd; c++)
                                {
                                    Dictionary<string, object> cellInfo = ReadGridCell(gridPat, r, c);
                                    string txt = cellInfo.ContainsKey("text") && cellInfo["text"] != null ? cellInfo["text"].ToString() : "";
                                    cells.Add(SanitizePipe(txt));
                                }
                                rows.Add("r" + r.ToString(CultureInfo.InvariantCulture) + "|" + string.Join("|", cells.ToArray()));
                            }
                            if (rows.Count > 0)
                            {
                                res["rows"] = rows;
                            }
                        }
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref gridPat);
                    }
                }
                else
                {
                    methodUsed = "UIA_TreeWalker_LegacyGridFallback";
                    List<string> fallbackRows = ReadLegacyGridRowsViaWalker(gridEl, startRow, maxRows, maxCols);
                    res["row_count"] = fallbackRows.Count;
                    if (fallbackRows.Count > 0)
                    {
                        res["rows"] = fallbackRows;
                    }
                }
            }
            finally
            {
                if (releaseEl)
                {
                    UiaCom.SafeRelease(ref gridEl);
                }
            }

            sw.Stop();
            res["ok"] = true;
            if (autoUnminimized)
            {
                res["auto_unminimized"] = true;
            }
            AttachAntiHallucinationTelemetry(res, methodUsed, sw.ElapsedMilliseconds, targetWindowHwnd, before);
            return res;
        }

        private Dictionary<string, object> ReadGridCell(IntPtr gridPat, int row, int col)
        {
            Dictionary<string, object> cell = new Dictionary<string, object>();
            cell["row"] = row;
            cell["col"] = col;
            IntPtr cellEl = IntPtr.Zero;
            int hr = UiaCom.GetVtableDelegate<UiaCom.GridGetItemDelegate>(gridPat, 3)(gridPat, row, col, out cellEl);
            if (hr == 0 && cellEl != IntPtr.Zero)
            {
                try
                {
                    int ct = UiaCom.GetElementControlType(cellEl);
                    string name = UiaCom.GetElementName(cellEl);
                    string val = null;
                    InspectElementPatterns(cellEl, ct, name, true, out val);
                    string text = !string.IsNullOrEmpty(val) ? val : name;
                    if (!string.IsNullOrEmpty(text)) cell["text"] = text;
                    if (!string.IsNullOrEmpty(name) && !string.Equals(name, text, StringComparison.Ordinal)) cell["name"] = name;
                    if (!string.IsNullOrEmpty(val) && !string.Equals(val, text, StringComparison.Ordinal)) cell["value"] = val;
                }
                finally
                {
                    UiaCom.SafeRelease(ref cellEl);
                }
            }
            return cell;
        }

        private List<string> ExtractTableColumnHeaders(IntPtr gridEl)
        {
            List<string> headers = new List<string>();
            IntPtr tablePat = UiaCom.ElementGetPattern(gridEl, UiaCom.UIA_TablePatternId);
            if (tablePat == IntPtr.Zero) return headers;
            IntPtr headerArr = IntPtr.Zero;
            try
            {
                int hr = UiaCom.GetVtableDelegate<UiaCom.GetPtrDelegate>(tablePat, 4)(tablePat, out headerArr);
                if (hr == 0 && headerArr != IntPtr.Zero)
                {
                    int len = UiaCom.GetArrayLength(headerArr);
                    for (int i = 0; i < len; i++)
                    {
                        IntPtr hEl = UiaCom.GetArrayElement(headerArr, i);
                        if (hEl != IntPtr.Zero)
                        {
                            headers.Add(UiaCom.GetElementName(hEl));
                            UiaCom.SafeRelease(ref hEl);
                        }
                    }
                }
            }
            finally
            {
                UiaCom.SafeRelease(ref headerArr);
                UiaCom.SafeRelease(ref tablePat);
            }
            return headers;
        }

        private List<string> ReadLegacyGridRowsViaWalker(IntPtr gridEl, int startRow, int maxRows, int maxCols)
        {
            List<string> rows = new List<string>();
            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            if (walker == IntPtr.Zero) return rows;

            try
            {
                int currentRowIdx = 0;
                IntPtr child = UiaCom.WalkerGetFirstChild(walker, gridEl);
                while (child != IntPtr.Zero && rows.Count < maxRows)
                {
                    IntPtr next = UiaCom.WalkerGetNextSibling(walker, child);
                    try
                    {
                        int ct = UiaCom.GetElementControlType(child);
                        string role = UiaCom.ControlTypeIdToRole(ct);
                        if (role == "DataItem" || role == "ListItem" || role == "Custom" || role == "TreeItem")
                        {
                            if (currentRowIdx >= startRow)
                            {
                                List<string> cells = new List<string>();
                                IntPtr cellEl = UiaCom.WalkerGetFirstChild(walker, child);
                                while (cellEl != IntPtr.Zero && cells.Count < maxCols)
                                {
                                    IntPtr nextCell = UiaCom.WalkerGetNextSibling(walker, cellEl);
                                    try
                                    {
                                        int cellCt = UiaCom.GetElementControlType(cellEl);
                                        string cellName = UiaCom.GetElementName(cellEl);
                                        string val = null;
                                        InspectElementPatterns(cellEl, cellCt, cellName, true, out val);
                                        string cellTxt = !string.IsNullOrEmpty(val) ? val : cellName;
                                        cells.Add(SanitizePipe(cellTxt));
                                    }
                                    finally
                                    {
                                        UiaCom.SafeRelease(ref cellEl);
                                    }
                                    cellEl = nextCell;
                                }
                                if (cellEl != IntPtr.Zero) UiaCom.SafeRelease(ref cellEl);

                                if (cells.Count == 0)
                                {
                                    string rowName = UiaCom.GetElementName(child);
                                    string rowVal = null;
                                    InspectElementPatterns(child, ct, rowName, true, out rowVal);
                                    string fallbackTxt = !string.IsNullOrEmpty(rowVal) ? rowVal : rowName;
                                    cells.Add(SanitizePipe(fallbackTxt));
                                }

                                rows.Add("r" + currentRowIdx.ToString(CultureInfo.InvariantCulture) + "|" + string.Join("|", cells.ToArray()));
                            }
                            currentRowIdx++;
                        }
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref child);
                    }
                    child = next;
                }
                if (child != IntPtr.Zero) UiaCom.SafeRelease(ref child);
            }
            finally
            {
                UiaCom.SafeRelease(ref walker);
            }
            return rows;
        }



        // ====================================================================
        // 7. cu_ocr_window / bg_ocr_window
        // ====================================================================
        private Dictionary<string, object> HandleOcrWindow(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            IntPtr targetHwnd = ResolveWindowHwnd(p);
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                sw.Stop();
                return BuildWindowNotFoundResult("cu_inspect(mode:'ocr')", targetHwnd);
            }

            FocusTelemetryState before = CaptureTelemetryState(targetHwnd);
            bool autoUnminimized = EnsureWindowUnminimized(targetHwnd, p);
            string languageTag = GetStringParam(p, "language", "").Trim();
            string captureMode = GetStringParam(p, "capture_mode", "auto").Trim().ToLowerInvariant();
            string query = GetStringParam(p, "query", "").Trim();
            bool includeWords = GetBoolParam(p, "include_words", false);
            bool verbose = GetBoolParam(p, "verbose", false);

            NativeMethods.RECT winRc;
            NativeMethods.GetWindowRect(targetHwnd, out winRc);
            int width = winRc.Right - winRc.Left;
            int height = winRc.Bottom - winRc.Top;

            const string ocrHint = "Usa subito cx,cy (centro esatto) in cu_run combinando eventuali @s1:btn_* gia noti, MAI rect.x/y, e NON chiamare cu_screenshot di controllo.";

            if (width <= 4 || height <= 4 || NativeMethods.IsIconic(targetHwnd))
            {
                Dictionary<string, object> minRes = new Dictionary<string, object>();
                minRes["ok"] = false;
                if (autoUnminimized)
                {
                    minRes["auto_unminimized"] = true;
                }
                minRes["warning"] = "window_minimized_or_invalid_bounds";
                minRes["error"] = "Window is minimized or has zero area; cannot capture bitmap for OCR.";
                minRes["hint"] = ocrHint;
                AttachAntiHallucinationTelemetry(minRes, "WinRT_OCR_Skipped", sw.ElapsedMilliseconds, targetHwnd, before);
                return minRes;
            }

            string actualCaptureMethod = "PrintWindow_PW_RENDERFULLCONTENT";
            bool isBlank = false;
            Bitmap capturedBmp = null;
            string tempPngPath = Path.Combine(Path.GetTempPath(), "cu_ocr_" + Guid.NewGuid().ToString("N") + ".png");

            try
            {
                bool isShellLivePopup = IsWin32TrackingMenuWindow(targetHwnd) ||
                    string.Equals(NativeMethods.GetWindowClass(targetHwnd), "TopLevelWindowForOverflowXamlIsland", StringComparison.OrdinalIgnoreCase);
                if (captureMode == "screen_region" || (captureMode == "auto" && isShellLivePopup))
                {
                    capturedBmp = CaptureVirtualRectBitBlt(winRc.Left, winRc.Top, width, height);
                    actualCaptureMethod = (isShellLivePopup && captureMode == "auto") ? "ShellPopup_ScreenRegion_BitBlt" : "ScreenRegion_BitBlt";
                    isBlank = IsBitmapMostlyBlank(capturedBmp);
                }
                else
                {
                    capturedBmp = CaptureViaPrintWindow(targetHwnd, width, height);
                    isBlank = IsBitmapMostlyBlank(capturedBmp);
                    if (isBlank)
                    {
                        if (capturedBmp != null)
                        {
                            capturedBmp.Dispose();
                            capturedBmp = null;
                        }
                        Thread.Sleep(130);
                        capturedBmp = CaptureViaPrintWindow(targetHwnd, width, height);
                        isBlank = IsBitmapMostlyBlank(capturedBmp);
                        if (!isBlank)
                        {
                            actualCaptureMethod = "PrintWindow_PW_RENDERFULLCONTENT_Retry";
                        }
                    }
                    if (isBlank && captureMode == "auto")
                    {
                        int targetZOrder = 0;
                        string occludedBy = null;
                        EvaluateWindowOcclusionForBitBlt(targetHwnd, winRc, out targetZOrder, out occludedBy);
                        if (targetZOrder > 0)
                        {
                            if (capturedBmp != null)
                            {
                                capturedBmp.Dispose();
                                capturedBmp = null;
                            }
                            sw.Stop();
                            return BuildOccludedCaptureFailedResult(
                                targetHwnd,
                                winRc,
                                targetZOrder,
                                occludedBy,
                                autoUnminimized,
                                before,
                                sw.ElapsedMilliseconds,
                                true);
                        }
                        if (capturedBmp != null)
                        {
                            capturedBmp.Dispose();
                            capturedBmp = null;
                        }
                        capturedBmp = CaptureVirtualRectBitBlt(winRc.Left, winRc.Top, width, height);
                        actualCaptureMethod = "AutoFallback_ScreenRegion_BitBlt";
                        isBlank = IsBitmapMostlyBlank(capturedBmp);
                    }
                }

                double ocrScaleX = 1.0;
                double ocrScaleY = 1.0;
                if (capturedBmp != null && capturedBmp.Width > 0 && capturedBmp.Height > 0)
                {
                    double scale = Math.Min(2.0, Math.Min(2600.0 / (double)capturedBmp.Width, 2600.0 / (double)capturedBmp.Height));
                    if (scale < 1.0)
                    {
                        scale = 1.0;
                    }
                    if (scale > 1.01)
                    {
                        int scaledW = Math.Min(2600, Math.Max(1, (int)Math.Round(capturedBmp.Width * scale)));
                        int scaledH = Math.Min(2600, Math.Max(1, (int)Math.Round(capturedBmp.Height * scale)));
                        ocrScaleX = (double)scaledW / (double)capturedBmp.Width;
                        ocrScaleY = (double)scaledH / (double)capturedBmp.Height;
                        Bitmap upscaledBmp = new Bitmap(scaledW, scaledH, PixelFormat.Format32bppArgb);
                        using (Graphics g = Graphics.FromImage(upscaledBmp))
                        {
                            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                            g.SmoothingMode = SmoothingMode.HighQuality;
                            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                            g.CompositingQuality = CompositingQuality.HighQuality;
                            using (ImageAttributes ia = new ImageAttributes())
                            {
                                ia.SetWrapMode(WrapMode.TileFlipXY);
                                g.DrawImage(
                                    capturedBmp,
                                    new Rectangle(0, 0, scaledW, scaledH),
                                    0,
                                    0,
                                    capturedBmp.Width,
                                    capturedBmp.Height,
                                    GraphicsUnit.Pixel,
                                    ia);
                            }
                        }
                        capturedBmp.Dispose();
                        capturedBmp = upscaledBmp;
                    }
                }

                capturedBmp.Save(tempPngPath, ImageFormat.Png);
                capturedBmp.Dispose();
                capturedBmp = null;

                Dictionary<string, object> ocrData = RunWinRtOcrOnPngFile(tempPngPath, languageTag, winRc.Left, winRc.Top, query, includeWords, verbose, ocrScaleX, ocrScaleY);
                sw.Stop();

                ocrData["ok"] = true;
                ocrData["hwnd"] = FormatHwnd(targetHwnd);
                if (autoUnminimized)
                {
                    ocrData["auto_unminimized"] = true;
                }
                ocrData["capture_method"] = actualCaptureMethod;
                if (isBlank)
                {
                    ocrData["is_blank_frame"] = true;
                    ocrData["warning"] = "captured_frame_appears_blank_or_black";
                }
                ocrData["window_bounds"] = BuildBoundsDict(winRc);
                ocrData["hint"] = ocrHint;
                AttachAntiHallucinationTelemetry(ocrData, "WinRT_OcrEngine_" + actualCaptureMethod, sw.ElapsedMilliseconds, targetHwnd, before);
                return ocrData;
            }
            finally
            {
                if (capturedBmp != null)
                {
                    capturedBmp.Dispose();
                }
                try
                {
                    if (File.Exists(tempPngPath))
                    {
                        File.Delete(tempPngPath);
                    }
                }
                catch
                {
                }
            }
        }

        private static Bitmap CaptureViaPrintWindow(IntPtr hwnd, int width, int height)
        {
            Bitmap bmp = new Bitmap(width, height, PixelFormat.Format24bppRgb);
            using (Graphics g = Graphics.FromImage(bmp))
            {
                IntPtr hdc = g.GetHdc();
                try
                {
                    bool ok = NativeMethods.PrintWindow(hwnd, hdc, NativeMethods.PW_RENDERFULLCONTENT);
                    if (!ok)
                    {
                        NativeMethods.PrintWindow(hwnd, hdc, 0);
                    }
                }
                finally
                {
                    g.ReleaseHdc(hdc);
                }
            }
            return bmp;
        }

        private void EvaluateWindowOcclusionForBitBlt(
            IntPtr targetHwnd,
            NativeMethods.RECT targetRect,
            out int zOrder,
            out string occludedBy)
        {
            zOrder = 0;
            occludedBy = null;
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                zOrder = 1;
                return;
            }

            IntPtr fgHwnd = NativeMethods.GetForegroundWindow();
            if (fgHwnd == targetHwnd)
            {
                return;
            }

            int aboveOccludingCount = 0;
            IntPtr firstOccludingHwnd = IntPtr.Zero;
            bool foundTarget = false;

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (hWnd == targetHwnd)
                {
                    foundTarget = true;
                    return false;
                }
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsIconic(hWnd))
                {
                    return true;
                }
                string clsName = NativeMethods.GetWindowClass(hWnd) ?? "";
                bool isUwpCoreWin = string.Equals(clsName, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase);
                if (!isUwpCoreWin && NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }
                if (string.Equals(clsName, "Shell_TrayWnd", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(clsName, "Shell_SecondaryTrayWnd", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(clsName, "Progman", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(clsName, "WorkerW", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(clsName, "tooltips_class32", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(clsName, "SysShadow", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(clsName, "IME", StringComparison.Ordinal) ||
                    string.Equals(clsName, "MSCTFIME UI", StringComparison.Ordinal) ||
                    FocusTelemetry.IsNonActivatingStopOverlayWindow(hWnd))
                {
                    return true;
                }

                NativeMethods.RECT ur;
                if (!NativeMethods.GetWindowRect(hWnd, out ur))
                {
                    return true;
                }
                if (ur.Right <= ur.Left || ur.Bottom <= ur.Top)
                {
                    return true;
                }

                int ix1 = Math.Max(targetRect.Left, ur.Left);
                int iy1 = Math.Max(targetRect.Top, ur.Top);
                int ix2 = Math.Min(targetRect.Right, ur.Right);
                int iy2 = Math.Min(targetRect.Bottom, ur.Bottom);
                if (ix2 > ix1 && iy2 > iy1)
                {
                    aboveOccludingCount++;
                    if (firstOccludingHwnd == IntPtr.Zero)
                    {
                        firstOccludingHwnd = hWnd;
                    }
                }
                return true;
            });

            if (aboveOccludingCount > 0)
            {
                zOrder = aboveOccludingCount;
                occludedBy = BuildWindowBriefString(firstOccludingHwnd);
            }
            else if (!foundTarget)
            {
                int rawRank = GetWindowZOrderRank(targetHwnd);
                zOrder = (rawRank > 1) ? (rawRank - 1) : 1;
                occludedBy = BuildWindowBriefString(fgHwnd);
            }
        }

        private Dictionary<string, object> BuildOccludedCaptureFailedResult(
            IntPtr targetHwnd,
            NativeMethods.RECT winRc,
            int targetZOrder,
            string occludedBy,
            bool autoUnminimized,
            FocusTelemetryState before,
            long elapsedMs,
            bool isOcr)
        {
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            if (!isOcr)
            {
                res["scope"] = "window";
            }
            res["hwnd"] = FormatHwnd(targetHwnd);
            string winTitle = NativeMethods.GetWindowTitle(targetHwnd);
            if (!string.IsNullOrEmpty(winTitle))
            {
                res["window_title"] = winTitle;
            }
            if (autoUnminimized)
            {
                res["auto_unminimized"] = true;
            }
            res["error"] = "capture_failed_occluded";
            res["target_z_order"] = targetZOrder;
            if (!string.IsNullOrEmpty(occludedBy))
            {
                res["occluded_by"] = occludedBy;
            }
            res["window_bounds"] = BuildBoundsDict(winRc);
            if (isOcr)
            {
                res["capture_method"] = "PrintWindow_Blocked_Occluded";
            }
            else
            {
                res["capture_method_used"] = "PrintWindow_Blocked_Occluded";
            }
            res["hint"] = "Target window is occluded (z_order > 0) and PrintWindow returned a blank frame; bring it to front with cu_run(action='window_state', state='focus', hwnd='" + FormatHwnd(targetHwnd) + "') before capturing. Do NOT retry capture unless focus returns activated=true or unoccluded=true (otherwise minimize/move the occluding window or ask the user to bring it to front).";
            AttachAntiHallucinationTelemetry(
                res,
                isOcr ? "WinRT_OCR_Blocked_Occluded" : "Screenshot_Blocked_Occluded",
                elapsedMs,
                targetHwnd,
                before);
            return res;
        }

        private static Bitmap CaptureVirtualRectBitBlt(int x, int y, int width, int height)
        {
            if (width <= 0 || height <= 0)
            {
                throw new ArgumentException("Invalid capture dimensions.");
            }

            IntPtr hdcScreen = NativeMethods.GetDC(IntPtr.Zero);
            if (hdcScreen == IntPtr.Zero)
            {
                int err = Marshal.GetLastWin32Error();
                throw new InvalidOperationException(string.Format(CultureInfo.InvariantCulture, "GetDC(NULL) failed (Win32 error {0})", err));
            }

            IntPtr hdcMem = IntPtr.Zero;
            IntPtr hbm = IntPtr.Zero;
            IntPtr hbmOld = IntPtr.Zero;
            try
            {
                hdcMem = NativeMethods.CreateCompatibleDC(hdcScreen);
                if (hdcMem == IntPtr.Zero)
                {
                    int err = Marshal.GetLastWin32Error();
                    throw new InvalidOperationException(string.Format(CultureInfo.InvariantCulture, "CreateCompatibleDC failed (Win32 error {0})", err));
                }

                hbm = NativeMethods.CreateCompatibleBitmap(hdcScreen, width, height);
                if (hbm == IntPtr.Zero)
                {
                    int err = Marshal.GetLastWin32Error();
                    throw new InvalidOperationException(string.Format(CultureInfo.InvariantCulture, "CreateCompatibleBitmap failed (Win32 error {0})", err));
                }

                hbmOld = NativeMethods.SelectObject(hdcMem, hbm);
                if (!NativeMethods.BitBlt(hdcMem, 0, 0, width, height, hdcScreen, x, y, NativeMethods.RASTER_OP))
                {
                    int err = Marshal.GetLastWin32Error();
                    throw new InvalidOperationException(string.Format(CultureInfo.InvariantCulture, "BitBlt failed (Win32 error {0})", err));
                }

                NativeMethods.BITMAPINFO bmi = new NativeMethods.BITMAPINFO();
                bmi.bmiHeader.biSize = (uint)Marshal.SizeOf(typeof(NativeMethods.BITMAPINFOHEADER));
                bmi.bmiHeader.biWidth = width;
                bmi.bmiHeader.biHeight = -height;
                bmi.bmiHeader.biPlanes = 1;
                bmi.bmiHeader.biBitCount = 32;
                bmi.bmiHeader.biCompression = 0;

                Bitmap bmp = new Bitmap(width, height, PixelFormat.Format32bppRgb);
                BitmapData bmpData = bmp.LockBits(new Rectangle(0, 0, width, height), ImageLockMode.WriteOnly, PixelFormat.Format32bppRgb);
                try
                {
                    int copied = NativeMethods.GetDIBits(hdcMem, hbm, 0, (uint)height, bmpData.Scan0, ref bmi, 0);
                    if (copied != height)
                    {
                        int err = Marshal.GetLastWin32Error();
                        throw new InvalidOperationException(string.Format(CultureInfo.InvariantCulture, "GetDIBits copied {0}/{1} lines (Win32 error {2})", copied, height, err));
                    }
                }
                finally
                {
                    bmp.UnlockBits(bmpData);
                }
                return bmp;
            }
            finally
            {
                if (hdcMem != IntPtr.Zero && hbmOld != IntPtr.Zero)
                {
                    NativeMethods.SelectObject(hdcMem, hbmOld);
                }
                if (hbm != IntPtr.Zero)
                {
                    NativeMethods.DeleteObject(hbm);
                }
                if (hdcMem != IntPtr.Zero)
                {
                    NativeMethods.DeleteDC(hdcMem);
                }
                if (hdcScreen != IntPtr.Zero)
                {
                    NativeMethods.ReleaseDC(IntPtr.Zero, hdcScreen);
                }
            }
        }

        private static bool IsBitmapMostlyBlank(Bitmap bmp)
        {
            if (bmp == null) return true;
            int w = bmp.Width;
            int h = bmp.Height;
            int stepX = Math.Max(1, w / 20);
            int stepY = Math.Max(1, h / 20);

            Color first = bmp.GetPixel(w / 2, h / 2);
            int nonUniformSamples = 0;

            for (int y = stepY / 2; y < h; y += stepY)
            {
                for (int x = stepX / 2; x < w; x += stepX)
                {
                    Color c = bmp.GetPixel(x, y);
                    if (Math.Abs(c.R - first.R) > 6 || Math.Abs(c.G - first.G) > 6 || Math.Abs(c.B - first.B) > 6)
                    {
                        nonUniformSamples++;
                        if (nonUniformSamples >= 3)
                        {
                            return false;
                        }
                    }
                }
            }
            return true;
        }

        private static T AwaitWinRt<T>(IAsyncOperation<T> op, int timeoutMs)
        {
            ManualResetEventSlim ev = new ManualResetEventSlim(false);
            op.Completed = new AsyncOperationCompletedHandler<T>(delegate(IAsyncOperation<T> info, AsyncStatus status)
            {
                try
                {
                    ev.Set();
                }
                catch
                {
                }
            });
            if (op.Status != AsyncStatus.Started)
            {
                try
                {
                    ev.Set();
                }
                catch
                {
                }
            }
            if (!ev.Wait(timeoutMs))
            {
                throw new TimeoutException("WinRT IAsyncOperation timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms");
            }
            return op.GetResults();
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct WinRtRect
        {
            public float X;
            public float Y;
            public float Width;
            public float Height;
        }

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int GetWinRtRectDelegate(IntPtr self, out WinRtRect rect);

        private static readonly Guid IID_IOcrWord = new Guid("3C2A477A-5CD9-3525-BA2A-23D1E0A68A1D");

        private static void GetOcrWordBounds(OcrWord word, out float x, out float y, out float w, out float h)
        {
            x = 0f;
            y = 0f;
            w = 0f;
            h = 0f;
            if (word == null) return;

            IntPtr unk = IntPtr.Zero;
            IntPtr pOcrWord = IntPtr.Zero;
            try
            {
                unk = Marshal.GetIUnknownForObject(word);
                Guid iid = IID_IOcrWord;
                int hr = Marshal.QueryInterface(unk, ref iid, out pOcrWord);
                if (hr == 0 && pOcrWord != IntPtr.Zero)
                {
                    WinRtRect rc = new WinRtRect();
                    int hrRect = UiaCom.GetVtableDelegate<GetWinRtRectDelegate>(pOcrWord, 6)(pOcrWord, out rc);
                    if (hrRect == 0)
                    {
                        x = rc.X;
                        y = rc.Y;
                        w = rc.Width;
                        h = rc.Height;
                    }
                }
            }
            finally
            {
                UiaCom.SafeRelease(ref pOcrWord);
                UiaCom.SafeRelease(ref unk);
            }
        }

        private static Dictionary<string, object> RunWinRtOcrOnPngFile(string pngPath, string languageTag, int winLeft, int winTop, string query, bool includeWords, bool verbose = false, double scaleX = 1.0, double scaleY = 1.0)
        {
            OcrEngine engine = null;
            if (!string.IsNullOrEmpty(languageTag))
            {
                try
                {
                    Language lang = new Language(languageTag);
                    if (OcrEngine.IsLanguageSupported(lang))
                    {
                        engine = OcrEngine.TryCreateFromLanguage(lang);
                    }
                }
                catch
                {
                }
            }
            if (engine == null)
            {
                engine = OcrEngine.TryCreateFromUserProfileLanguages();
            }
            if (engine == null)
            {
                Language fallbackEn = new Language("en-US");
                if (OcrEngine.IsLanguageSupported(fallbackEn))
                {
                    engine = OcrEngine.TryCreateFromLanguage(fallbackEn);
                }
            }
            if (engine == null)
            {
                throw new InvalidOperationException("Windows.Media.Ocr could not initialize any OcrEngine language pack.");
            }

            StorageFile file = AwaitWinRt(StorageFile.GetFileFromPathAsync(pngPath), 5000);
            IRandomAccessStream stream = AwaitWinRt(file.OpenAsync(FileAccessMode.Read), 5000);
            SoftwareBitmap softBmp = null;
            try
            {
                BitmapDecoder decoder = AwaitWinRt(BitmapDecoder.CreateAsync(stream), 5000);
                softBmp = AwaitWinRt(decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied), 5000);
                OcrResult ocrResult = AwaitWinRt(engine.RecognizeAsync(softBmp), 15000);

                List<Dictionary<string, object>> linesList = new List<Dictionary<string, object>>();
                IReadOnlyList<OcrLine> lines = ocrResult.Lines;
                for (int i = 0; i < lines.Count; i++)
                {
                    OcrLine line = lines[i];
                    if (query.Length > 0 && (line.Text == null || line.Text.IndexOf(query, StringComparison.OrdinalIgnoreCase) < 0))
                    {
                        continue;
                    }
                    List<Dictionary<string, object>> wordsList = includeWords ? new List<Dictionary<string, object>>() : null;
                    IReadOnlyList<OcrWord> words = line.Words;

                    double minX = double.MaxValue;
                    double minY = double.MaxValue;
                    double maxX = 0;
                    double maxY = 0;

                    double invScaleX = (scaleX > 1.0) ? (1.0 / scaleX) : 1.0;
                    double invScaleY = (scaleY > 1.0) ? (1.0 / scaleY) : 1.0;

                    for (int j = 0; j < words.Count; j++)
                    {
                        OcrWord w = words[j];
                        float rx;
                        float ry;
                        float rw;
                        float rh;
                        GetOcrWordBounds(w, out rx, out ry, out rw, out rh);

                        double sx = rx * invScaleX;
                        double sy = ry * invScaleY;
                        double sw = rw * invScaleX;
                        double sh = rh * invScaleY;

                        if (sx < minX) minX = sx;
                        if (sy < minY) minY = sy;
                        if (sx + sw > maxX) maxX = sx + sw;
                        if (sy + sh > maxY) maxY = sy + sh;

                        if (includeWords)
                        {
                            int wx = (int)Math.Round(sx);
                            int wy = (int)Math.Round(sy);
                            int ww = (int)Math.Round(sw);
                            int wh = (int)Math.Round(sh);
                            int wcx = wx + (ww / 2);
                            int wcy = wy + (wh / 2);
                            Dictionary<string, object> wDict = new Dictionary<string, object>();
                            wDict["text"] = w.Text;
                            wDict["cx"] = wcx;
                            wDict["cy"] = wcy;
                            wDict["x"] = wx;
                            wDict["y"] = wy;
                            wDict["w"] = ww;
                            wDict["h"] = wh;
                            wDict["screen_cx"] = winLeft + wcx;
                            wDict["screen_cy"] = winTop + wcy;
                            wordsList.Add(wDict);
                        }
                    }

                    bool detailed = includeWords || verbose;
                    Dictionary<string, object> lineDict = new Dictionary<string, object>();
                    if (detailed)
                    {
                        lineDict["text"] = line.Text;
                        if (words.Count > 0)
                        {
                            int lx = (int)Math.Round(minX);
                            int ly = (int)Math.Round(minY);
                            int lw = (int)Math.Round(maxX - minX);
                            int lh = (int)Math.Round(maxY - minY);
                            int cx = lx + (lw / 2);
                            int cy = ly + (lh / 2);
                            lineDict["cx"] = cx;
                            lineDict["cy"] = cy;
                            lineDict["x"] = lx;
                            lineDict["y"] = ly;
                            lineDict["w"] = lw;
                            lineDict["h"] = lh;
                            lineDict["screen_cx"] = winLeft + cx;
                            lineDict["screen_cy"] = winTop + cy;
                        }
                        if (includeWords && wordsList != null)
                        {
                            lineDict["words"] = wordsList;
                        }
                    }
                    else
                    {
                        if (words.Count > 0)
                        {
                            int lx = (int)Math.Round(minX);
                            int ly = (int)Math.Round(minY);
                            int lw = (int)Math.Round(maxX - minX);
                            int lh = (int)Math.Round(maxY - minY);
                            lineDict["cx"] = lx + (lw / 2);
                            lineDict["cy"] = ly + (lh / 2);
                            lineDict["rect"] = string.Format(CultureInfo.InvariantCulture, "{0},{1},{2},{3}", lx, ly, lw, lh);
                        }
                        lineDict["text"] = line.Text;
                    }
                    linesList.Add(lineDict);
                }

                Dictionary<string, object> output = new Dictionary<string, object>();
                string langTag = engine.RecognizerLanguage != null ? engine.RecognizerLanguage.LanguageTag : "";
                if (!string.IsNullOrEmpty(langTag))
                {
                    output["language"] = langTag;
                }
                if (query.Length == 0)
                {
                    if ((includeWords || verbose || linesList.Count == 0) && !string.IsNullOrEmpty(ocrResult.Text))
                    {
                        output["text"] = ocrResult.Text;
                    }
                }
                else
                {
                    output["filtered_by"] = query;
                    output["total_line_count"] = lines.Count;
                }
                output["line_count"] = linesList.Count;
                if (linesList.Count > 0)
                {
                    output["lines"] = linesList;
                }
                return output;
            }
            finally
            {
                if (softBmp != null) softBmp.Dispose();
                if (stream != null) stream.Dispose();
            }
        }

        // ====================================================================
        // 7B. cu_screenshot / bg_screenshot (Window + Multi-Monitor GDI BitBlt)
        // ====================================================================
        private Dictionary<string, object> HandleScreenshot(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();
            ClearLatestShot();

            string scope = GetStringParam(p, "scope", "").Trim().ToLowerInvariant();
            bool hasTargetSelector =
                GetStringParam(p, "hwnd", "").Trim().Length > 0 ||
                GetStringParam(p, "target", "").Trim().Length > 0 ||
                GetStringParam(p, "shell_target", "").Trim().Length > 0 ||
                GetStringParam(p, "class_name", "").Trim().Length > 0 ||
                GetStringParam(p, "filter_class", "").Trim().Length > 0 ||
                GetStringParam(p, "process", "").Trim().Length > 0 ||
                GetStringParam(p, "process_name", "").Trim().Length > 0 ||
                GetStringParam(p, "filter_process", "").Trim().Length > 0 ||
                GetStringParam(p, "title", "").Trim().Length > 0 ||
                GetStringParam(p, "title_contains", "").Trim().Length > 0 ||
                GetStringParam(p, "filter_title", "").Trim().Length > 0;

            if (scope.Length == 0)
            {
                scope = hasTargetSelector ? "window" : "virtual_desktop";
            }

            if (scope == "virtual_desktop" || scope == "monitors" || scope == "all")
            {
                return CaptureMultiMonitorScreens(p, scope, sw);
            }

            if (scope != "window")
            {
                throw new ArgumentException("Unsupported screenshot scope: " + scope + ". Expected window, virtual_desktop, monitors, or all.");
            }

            IntPtr targetHwnd = ResolveWindowHwnd(p);
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                sw.Stop();
                return BuildWindowNotFoundResult("cu_screenshot", targetHwnd);
            }

            FocusTelemetryState before = CaptureTelemetryState(targetHwnd);
            bool autoUnminimized = EnsureWindowUnminimized(targetHwnd, p);

            string captureMode = GetStringParam(p, "capture_mode", "auto").Trim().ToLowerInvariant();
            bool drawGrid = GetBoolParam(p, "draw_grid", true);
            bool hasExplicitGridStep = HasExplicitGridStep(p);
            int gridStep = GetIntParam(p, "grid_step", 50);
            if (gridStep < 10) gridStep = 10;
            if (gridStep > 500) gridStep = 500;
            int effectiveGridStep = gridStep;
            string gridLabels = NormalizeGridLabels(GetStringParam(p, "grid_labels", "edges"));
            bool returnCompressedIfNeeded = GetBoolParam(p, "return_compressed_if_needed", false);
            long maxInlineBytes = GetLongParam(p, "max_inline_bytes", 150000L);
            if (maxInlineBytes <= 0) maxInlineBytes = 150000L;
            long inlineBase64MaxBytes = GetLongParam(p, "inline_base64_max_bytes", InlineBase64ThresholdBytes);
            if (inlineBase64MaxBytes < 0L) inlineBase64MaxBytes = 0L;
            int rawJpegQuality = GetIntParam(p, "jpeg_quality", 80);
            long jpegQuality = (rawJpegQuality >= 30 && rawJpegQuality <= 95) ? (long)rawJpegQuality : 80L;

            string outDirParam = GetStringParam(p, "out_dir", "").Trim();
            string shotsDir = outDirParam.Length > 0
                ? Path.GetFullPath(outDirParam)
                : Path.Combine(Path.GetTempPath(), "computer_use_shots");

            string rawOutPath = GetStringParam(p, "out_path", "").Trim();
            bool hasExplicitOutPath = rawOutPath.Length > 0;
            bool hasExplicitPngOutPath = hasExplicitOutPath &&
                rawOutPath.EndsWith(".png", StringComparison.OrdinalIgnoreCase);
            string outPath = rawOutPath;
            if (!hasExplicitOutPath)
            {
                Directory.CreateDirectory(shotsDir);
                string hwndHex = targetHwnd.ToInt64().ToString("X");
                string ts = DateTime.Now.ToString("yyyyMMdd_HHmmss_fff", CultureInfo.InvariantCulture);
                string autoExt = returnCompressedIfNeeded ? ".jpg" : ".png";
                outPath = Path.Combine(shotsDir, "shot_" + hwndHex + "_" + ts + autoExt);
            }
            else
            {
                outPath = Path.GetFullPath(outPath);
                string parentDir = Path.GetDirectoryName(outPath);
                if (!string.IsNullOrEmpty(parentDir) && !Directory.Exists(parentDir))
                {
                    Directory.CreateDirectory(parentDir);
                }
            }

            NativeMethods.RECT winRc;
            NativeMethods.GetWindowRect(targetHwnd, out winRc);
            int width = winRc.Right - winRc.Left;
            int height = winRc.Bottom - winRc.Top;

            if (width <= 4 || height <= 4 || NativeMethods.IsIconic(targetHwnd))
            {
                sw.Stop();
                Dictionary<string, object> minRes = new Dictionary<string, object>();
                minRes["ok"] = false;
                minRes["scope"] = "window";
                minRes["hwnd"] = FormatHwnd(targetHwnd);
                string minWinTitle = NativeMethods.GetWindowTitle(targetHwnd);
                if (!string.IsNullOrEmpty(minWinTitle)) minRes["window_title"] = minWinTitle;
                if (autoUnminimized) minRes["auto_unminimized"] = true;
                minRes["warning"] = "window_minimized_or_invalid_bounds";
                minRes["error"] = "Window is minimized or has zero area; cannot capture screenshot.";
                AttachAntiHallucinationTelemetry(minRes, "Screenshot_Skipped", sw.ElapsedMilliseconds, targetHwnd, before);
                return minRes;
            }

            string actualCaptureMethod = "PrintWindow_PW_RENDERFULLCONTENT";
            bool isBlank = false;
            Bitmap capturedBmp = null;
            bool hasCrop = false;
            int origW = width;
            int origH = height;
            int cropX = 0;
            int cropY = 0;
            int finalW = width;
            int finalH = height;
            Dictionary<string, object> compressMeta = new Dictionary<string, object>();
            Dictionary<string, object> verifySummary = null;

            List<Dictionary<string, object>> errors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> diagnostics = new List<Dictionary<string, object>>();

            try
            {
                using (InteractiveDesktopScope desk = new InteractiveDesktopScope(errors, diagnostics, true))
                {
                    bool isShellLivePopup = IsWin32TrackingMenuWindow(targetHwnd) ||
                        string.Equals(NativeMethods.GetWindowClass(targetHwnd), "TopLevelWindowForOverflowXamlIsland", StringComparison.OrdinalIgnoreCase);
                    if (captureMode == "screen_region" || (captureMode == "auto" && isShellLivePopup))
                    {
                        capturedBmp = CaptureVirtualRectBitBlt(winRc.Left, winRc.Top, width, height);
                        actualCaptureMethod = (isShellLivePopup && captureMode == "auto") ? "ShellPopup_ScreenRegion_BitBlt" : "ScreenRegion_BitBlt";
                        isBlank = IsBitmapMostlyBlank(capturedBmp);
                    }
                    else
                    {
                        capturedBmp = CaptureViaPrintWindow(targetHwnd, width, height);
                        isBlank = IsBitmapMostlyBlank(capturedBmp);
                        if (isBlank)
                        {
                            if (capturedBmp != null)
                            {
                                capturedBmp.Dispose();
                                capturedBmp = null;
                            }
                            Thread.Sleep(130);
                            capturedBmp = CaptureViaPrintWindow(targetHwnd, width, height);
                            isBlank = IsBitmapMostlyBlank(capturedBmp);
                            if (!isBlank)
                            {
                                actualCaptureMethod = "PrintWindow_PW_RENDERFULLCONTENT_Retry";
                            }
                        }
                        if (isBlank && captureMode == "auto")
                        {
                            int targetZOrder = 0;
                            string occludedBy = null;
                            EvaluateWindowOcclusionForBitBlt(targetHwnd, winRc, out targetZOrder, out occludedBy);
                            if (targetZOrder > 0)
                            {
                                if (capturedBmp != null)
                                {
                                    capturedBmp.Dispose();
                                    capturedBmp = null;
                                }
                                sw.Stop();
                                return BuildOccludedCaptureFailedResult(
                                    targetHwnd,
                                    winRc,
                                    targetZOrder,
                                    occludedBy,
                                    autoUnminimized,
                                    before,
                                    sw.ElapsedMilliseconds,
                                    false);
                            }
                            if (capturedBmp != null)
                            {
                                capturedBmp.Dispose();
                                capturedBmp = null;
                            }
                            capturedBmp = CaptureVirtualRectBitBlt(winRc.Left, winRc.Top, width, height);
                            actualCaptureMethod = "AutoFallback_ScreenRegion_BitBlt";
                            isBlank = IsBitmapMostlyBlank(capturedBmp);
                        }
                    }

                    origW = capturedBmp.Width;
                    origH = capturedBmp.Height;
                    TryParseCropRect(p, origW, origH, out hasCrop, out cropX, out cropY, out finalW, out finalH);
                    if (hasCrop)
                    {
                        CropBitmapSafe(ref capturedBmp, cropX, cropY, finalW, finalH);
                    }

                    effectiveGridStep = ResolveEffectiveGridStep(gridStep, hasExplicitGridStep, hasCrop, finalW, finalH);
                    if (drawGrid)
                    {
                        DrawCoordinateGridOverlay(capturedBmp, effectiveGridStep, gridLabels, cropX, cropY);
                    }

                    long shotBytes = 0L;
                    string encoderUsed = "gdiplus_png_bitblt";
                    outPath = SaveScreenshotAdaptive(
                        capturedBmp,
                        outPath,
                        hasExplicitPngOutPath,
                        returnCompressedIfNeeded,
                        maxInlineBytes,
                        jpegQuality,
                        compressMeta,
                        out shotBytes,
                        out encoderUsed,
                        inlineBase64MaxBytes);
                    string trackerKey = "screenshot:" + FormatHwnd(targetHwnd) +
                        (hasCrop ? (":" + cropX.ToString(CultureInfo.InvariantCulture) + "," + cropY.ToString(CultureInfo.InvariantCulture) + "," + finalW.ToString(CultureInfo.InvariantCulture) + "," + finalH.ToString(CultureInfo.InvariantCulture)) : "");
                    verifySummary = BuildVisualVerifySummaryFromBitmap(capturedBmp, shotBytes, trackerKey, hasCrop ? cropX : 0, hasCrop ? cropY : 0);
                }
            }
            finally
            {
                if (capturedBmp != null)
                {
                    capturedBmp.Dispose();
                }
            }

            sw.Stop();
            string normalizedPath = Path.GetFullPath(outPath).Replace('\\', '/');
            string winTitle = NativeMethods.GetWindowTitle(targetHwnd);
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["scope"] = "window";
            res["hwnd"] = FormatHwnd(targetHwnd);
            if (!string.IsNullOrEmpty(winTitle)) res["window_title"] = winTitle;
            res["file_path"] = normalizedPath;
            res["width"] = finalW;
            res["height"] = finalH;
            if (hasCrop)
            {
                res["original_width"] = origW;
                res["original_height"] = origH;
                res["crop"] = BuildCropDict(cropX, cropY, finalW, finalH);
            }
            foreach (KeyValuePair<string, object> kv in compressMeta)
            {
                res[kv.Key] = kv.Value;
            }
            if (!res.ContainsKey("latest_shot") && File.Exists(outPath))
            {
                res["latest_shot"] = GetLatestShotPath();
            }
            if (verifySummary != null)
            {
                res["verify_summary"] = verifySummary;
            }
            res["window_bounds"] = BuildBoundsDict(winRc);
            res["capture_id"] = RecordVisualStamp(targetHwnd, winRc);
            res["capture_method_used"] = actualCaptureMethod;
            if (isBlank) res["is_blank_frame"] = true;
            if (drawGrid)
            {
                res["draw_grid"] = true;
                res["grid_step"] = effectiveGridStep;
                res["grid_labels"] = gridLabels;
            }
            if (autoUnminimized) res["auto_unminimized"] = true;
            if (errors.Count > 0) res["errors"] = errors;
            if (diagnostics.Count > 0) res["diagnostics"] = diagnostics;

            AttachBlockingModalWarning(res, targetHwnd);
            AttachAntiHallucinationTelemetry(res, actualCaptureMethod, sw.ElapsedMilliseconds, targetHwnd, before);
            return res;
        }

        private Dictionary<string, object> CaptureMultiMonitorScreens(Dictionary<string, object> p, string scope, Stopwatch sw)
        {
            FocusTelemetryState before = CaptureTelemetryState(IntPtr.Zero);

            bool drawGrid = GetBoolParam(p, "draw_grid", true);
            bool hasExplicitGridStep = HasExplicitGridStep(p);
            int gridStep = GetIntParam(p, "grid_step", 50);
            if (gridStep < 10) gridStep = 10;
            if (gridStep > 500) gridStep = 500;
            int effectivePrimaryGridStep = gridStep;
            string gridLabels = NormalizeGridLabels(GetStringParam(p, "grid_labels", "edges"));
            bool returnCompressedIfNeeded = GetBoolParam(p, "return_compressed_if_needed", false);
            long maxInlineBytes = GetLongParam(p, "max_inline_bytes", 150000L);
            if (maxInlineBytes <= 0) maxInlineBytes = 150000L;
            long inlineBase64MaxBytes = GetLongParam(p, "inline_base64_max_bytes", InlineBase64ThresholdBytes);
            if (inlineBase64MaxBytes < 0L) inlineBase64MaxBytes = 0L;
            int rawJpegQuality = GetIntParam(p, "jpeg_quality", 80);
            long jpegQuality = (rawJpegQuality >= 30 && rawJpegQuality <= 95) ? (long)rawJpegQuality : 80L;

            string outDir = GetStringParam(p, "out_dir", "").Trim();
            if (outDir.Length == 0)
            {
                outDir = Path.Combine(Path.GetTempPath(), "computer_use_shots");
            }
            else
            {
                outDir = Path.GetFullPath(outDir);
            }
            Directory.CreateDirectory(outDir);

            List<Dictionary<string, object>> errors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);

            string desktopNote = "";
            List<Dictionary<string, object>> monitors = null;
            int vx = 0, vy = 0, vw = 0, vh = 0;
            Dictionary<string, object> vdCapture = null;
            List<Dictionary<string, object>> monitorCaptures = new List<Dictionary<string, object>>();
            string primaryFilePath = "";
            Dictionary<string, object> primaryExtraMeta = new Dictionary<string, object>();

            using (InteractiveDesktopScope desk = new InteractiveDesktopScope(errors, diagnostics, true))
            {
                desktopNote = desk.Note;
                monitors = EnumerateMonitors(errors);

                vx = NativeMethods.GetSystemMetrics(NativeMethods.SM_XVIRTUALSCREEN);
                vy = NativeMethods.GetSystemMetrics(NativeMethods.SM_YVIRTUALSCREEN);
                vw = NativeMethods.GetSystemMetrics(NativeMethods.SM_CXVIRTUALSCREEN);
                vh = NativeMethods.GetSystemMetrics(NativeMethods.SM_CYVIRTUALSCREEN);

                if (scope == "virtual_desktop" || scope == "all")
                {
                    Stopwatch capSw = Stopwatch.StartNew();
                    string vdPath = Path.Combine(outDir, returnCompressedIfNeeded ? "virtual_desktop.jpg" : "virtual_desktop.png");
                    bool vdHasCrop = false;
                    int vdCropX = 0, vdCropY = 0, vdFinalW = vw, vdFinalH = vh;
                    Dictionary<string, object> vdCompressMeta = new Dictionary<string, object>();
                    long vdFileBytes = 0L;
                    string vdEncoderLabel = "gdiplus_png_bitblt";

                    Bitmap vdBmp = CaptureVirtualRectBitBlt(vx, vy, vw, vh);
                    try
                    {
                        int vdOrigW = vdBmp.Width;
                        int vdOrigH = vdBmp.Height;
                        TryParseCropRect(p, vdOrigW, vdOrigH, out vdHasCrop, out vdCropX, out vdCropY, out vdFinalW, out vdFinalH);
                        if (vdHasCrop)
                        {
                            CropBitmapSafe(ref vdBmp, vdCropX, vdCropY, vdFinalW, vdFinalH);
                        }
                        int vdGridStep = ResolveEffectiveGridStep(gridStep, hasExplicitGridStep, vdHasCrop, vdFinalW, vdFinalH);
                        effectivePrimaryGridStep = vdGridStep;
                        if (drawGrid)
                        {
                            DrawCoordinateGridOverlay(vdBmp, vdGridStep, gridLabels, vdCropX, vdCropY);
                        }
                        vdPath = SaveScreenshotAdaptive(
                            vdBmp,
                            vdPath,
                            false,
                            returnCompressedIfNeeded,
                            maxInlineBytes,
                            jpegQuality,
                            vdCompressMeta,
                            out vdFileBytes,
                            out vdEncoderLabel,
                            inlineBase64MaxBytes);
                    }
                    finally
                    {
                        vdBmp.Dispose();
                    }
                    capSw.Stop();

                    string normVdPath = Path.GetFullPath(vdPath).Replace('\\', '/');
                    primaryFilePath = normVdPath;

                    vdCapture = new Dictionary<string, object>();
                    vdCapture["file_name"] = Path.GetFileName(vdPath);
                    vdCapture["file_path"] = normVdPath;
                    Dictionary<string, object> vdSize = new Dictionary<string, object>();
                    vdSize["width"] = vdFinalW;
                    vdSize["height"] = vdFinalH;
                    vdCapture["image_size"] = vdSize;
                    vdCapture["width"] = vdFinalW;
                    vdCapture["height"] = vdFinalH;
                    if (vdHasCrop)
                    {
                        vdCapture["original_width"] = vw;
                        vdCapture["original_height"] = vh;
                        vdCapture["crop"] = BuildCropDict(vdCropX, vdCropY, vdFinalW, vdFinalH);
                    }
                    foreach (KeyValuePair<string, object> kv in vdCompressMeta)
                    {
                        vdCapture[kv.Key] = kv.Value;
                    }
                    vdCapture["file_bytes"] = vdFileBytes;
                    vdCapture["encoder"] = vdEncoderLabel;
                    vdCapture["total_ms"] = capSw.ElapsedMilliseconds;

                    primaryExtraMeta["width"] = vdFinalW;
                    primaryExtraMeta["height"] = vdFinalH;
                    if (vdHasCrop)
                    {
                        primaryExtraMeta["original_width"] = vw;
                        primaryExtraMeta["original_height"] = vh;
                        primaryExtraMeta["crop"] = BuildCropDict(vdCropX, vdCropY, vdFinalW, vdFinalH);
                    }
                    foreach (KeyValuePair<string, object> kv in vdCompressMeta)
                    {
                        primaryExtraMeta[kv.Key] = kv.Value;
                    }
                }

                if (scope == "monitors" || scope == "all")
                {
                    for (int i = 0; i < monitors.Count; i++)
                    {
                        Dictionary<string, object> mon = monitors[i];
                        int idx = (int)mon["index"];
                        Dictionary<string, object> r = (Dictionary<string, object>)mon["physical_rect"];
                        int ml = (int)r["left"];
                        int mt = (int)r["top"];
                        int mw = (int)r["width"];
                        int mh = (int)r["height"];
                        string fname = "monitor_" + idx.ToString(CultureInfo.InvariantCulture) + (returnCompressedIfNeeded ? ".jpg" : ".png");
                        string mpath = Path.Combine(outDir, fname);

                        bool mHasCrop = false;
                        int mCropX = 0, mCropY = 0, mFinalW = mw, mFinalH = mh;
                        Dictionary<string, object> mCompressMeta = new Dictionary<string, object>();
                        long mFileBytes = 0L;
                        string mEncoderLabel = "gdiplus_png_bitblt";

                        Stopwatch mSw = Stopwatch.StartNew();
                        Bitmap mBmp = CaptureVirtualRectBitBlt(ml, mt, mw, mh);
                        try
                        {
                            int mOrigW = mBmp.Width;
                            int mOrigH = mBmp.Height;
                            TryParseCropRect(p, mOrigW, mOrigH, out mHasCrop, out mCropX, out mCropY, out mFinalW, out mFinalH);
                            if (mHasCrop)
                            {
                                CropBitmapSafe(ref mBmp, mCropX, mCropY, mFinalW, mFinalH);
                            }
                            int mGridStep = ResolveEffectiveGridStep(gridStep, hasExplicitGridStep, mHasCrop, mFinalW, mFinalH);
                            if (string.IsNullOrEmpty(primaryFilePath))
                            {
                                effectivePrimaryGridStep = mGridStep;
                            }
                            if (drawGrid)
                            {
                                DrawCoordinateGridOverlay(mBmp, mGridStep, gridLabels, mCropX, mCropY);
                            }
                            mpath = SaveScreenshotAdaptive(
                                mBmp,
                                mpath,
                                false,
                                returnCompressedIfNeeded,
                                maxInlineBytes,
                                jpegQuality,
                                mCompressMeta,
                                out mFileBytes,
                                out mEncoderLabel,
                                inlineBase64MaxBytes);
                        }
                        finally
                        {
                            mBmp.Dispose();
                        }
                        mSw.Stop();

                        string normMPath = Path.GetFullPath(mpath).Replace('\\', '/');
                        bool isPrimaryCapture = string.IsNullOrEmpty(primaryFilePath);
                        if (isPrimaryCapture)
                        {
                            primaryFilePath = normMPath;
                            primaryExtraMeta["width"] = mFinalW;
                            primaryExtraMeta["height"] = mFinalH;
                            if (mHasCrop)
                            {
                                primaryExtraMeta["original_width"] = mw;
                                primaryExtraMeta["original_height"] = mh;
                                primaryExtraMeta["crop"] = BuildCropDict(mCropX, mCropY, mFinalW, mFinalH);
                            }
                            foreach (KeyValuePair<string, object> kv in mCompressMeta)
                            {
                                primaryExtraMeta[kv.Key] = kv.Value;
                            }
                        }

                        Dictionary<string, object> mc = new Dictionary<string, object>();
                        mc["index"] = idx;
                        mc["device_name"] = mon["device_name"];
                        mc["is_primary"] = mon["is_primary"];
                        mc["file_name"] = Path.GetFileName(mpath);
                        mc["file_path"] = normMPath;
                        Dictionary<string, object> mSize = new Dictionary<string, object>();
                        mSize["width"] = mFinalW;
                        mSize["height"] = mFinalH;
                        mc["image_size"] = mSize;
                        mc["width"] = mFinalW;
                        mc["height"] = mFinalH;
                        if (mHasCrop)
                        {
                            mc["original_width"] = mw;
                            mc["original_height"] = mh;
                            mc["crop"] = BuildCropDict(mCropX, mCropY, mFinalW, mFinalH);
                        }
                        foreach (KeyValuePair<string, object> kv in mCompressMeta)
                        {
                            mc[kv.Key] = kv.Value;
                        }
                        mc["file_bytes"] = mFileBytes;
                        mc["encoder"] = mEncoderLabel;
                        mc["dpi"] = mon["dpi"];
                        mc["scaling_pct"] = mon["scaling_pct"];
                        mc["total_ms"] = mSw.ElapsedMilliseconds;
                        monitorCaptures.Add(mc);
                    }
                }
            }

            sw.Stop();
            Dictionary<string, object> captures = new Dictionary<string, object>();
            if (vdCapture != null) captures["virtual_desktop"] = vdCapture;
            if (monitorCaptures.Count > 0) captures["monitors"] = monitorCaptures;

            Dictionary<string, object> vdInfo = new Dictionary<string, object>();
            vdInfo["rect"] = BuildRectDict(vx, vy, vx + vw, vy + vh);

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["status"] = "success";
            res["scope"] = scope;
            res["dpi_mode"] = _dpiModeLabel;
            if (!string.IsNullOrEmpty(desktopNote)) res["desktop_attachment"] = desktopNote;
            res["monitors_count"] = monitors != null ? monitors.Count : 0;
            if (drawGrid)
            {
                res["draw_grid"] = true;
                res["grid_step"] = effectivePrimaryGridStep;
                res["grid_labels"] = gridLabels;
            }
            if (!string.IsNullOrEmpty(primaryFilePath))
            {
                res["file_path"] = primaryFilePath;
                Dictionary<string, object> multiVerify = BuildVisualVerifySummary(primaryFilePath, "screenshot:" + scope);
                if (multiVerify != null)
                {
                    res["verify_summary"] = multiVerify;
                }
            }
            foreach (KeyValuePair<string, object> kv in primaryExtraMeta)
            {
                res[kv.Key] = kv.Value;
            }
            if (!string.IsNullOrEmpty(primaryFilePath) && !res.ContainsKey("latest_shot"))
            {
                res["latest_shot"] = GetLatestShotPath();
            }
            res["out_dir"] = outDir.Replace('\\', '/');
            res["virtual_desktop"] = vdInfo;
            res["monitors"] = CompactMonitorsList(monitors);
            res["captures"] = captures;
            if (diagnostics.Count > 0) res["diagnostics"] = diagnostics;
            if (errors.Count > 0) res["errors"] = errors;
            AttachAntiHallucinationTelemetry(res, "GDI_BitBlt_MultiMonitor_" + scope, sw.ElapsedMilliseconds, IntPtr.Zero, before);
            return res;
        }

        private static string NormalizeGridLabels(string raw)
        {
            string v = (raw ?? "edges").Trim().ToLowerInvariant();
            if (v == "minimal" || v == "none" || v == "edges")
            {
                return v;
            }
            return "edges";
        }

        private static long GetLongParam(Dictionary<string, object> p, string key, long defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                long v;
                if (long.TryParse(p[key].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
                {
                    return v;
                }
            }
            return defaultVal;
        }

        private static bool TryGetCropInt(Dictionary<string, object> d, string k1, string k2, out int val)
        {
            val = 0;
            if (d == null) return false;
            object raw = null;
            if (d.ContainsKey(k1) && d[k1] != null) raw = d[k1];
            else if (!string.IsNullOrEmpty(k2) && d.ContainsKey(k2) && d[k2] != null) raw = d[k2];
            if (raw == null) return false;

            string s = raw.ToString().Trim();
            if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out val))
            {
                return true;
            }
            double dv;
            if (double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out dv))
            {
                val = (int)Math.Round(dv);
                return true;
            }
            return false;
        }

        private static void TryParseCropRect(
            Dictionary<string, object> p,
            int origW,
            int origH,
            out bool hasCrop,
            out int cropX,
            out int cropY,
            out int cropW,
            out int cropH)
        {
            hasCrop = false;
            cropX = 0;
            cropY = 0;
            cropW = origW;
            cropH = origH;

            if (p == null || !p.ContainsKey("crop") || p["crop"] == null)
            {
                return;
            }

            int rawX, rawY, rawW, rawH;
            if (!TryResolveSpatialRect(p["crop"], origW, origH, out rawX, out rawY, out rawW, out rawH))
            {
                throw new ArgumentException("Invalid 'crop' parameter: fields x, y, width, height (or left, top, right, bottom; ints or percentages) are required.");
            }

            if (rawW <= 0 || rawH <= 0)
            {
                throw new ArgumentException("Invalid 'crop' dimensions: width and height must be > 0.");
            }

            int x1 = Math.Max(0, rawX);
            int y1 = Math.Max(0, rawY);
            int x2 = Math.Min(origW, rawX + rawW);
            int y2 = Math.Min(origH, rawY + rawH);
            int w = x2 - x1;
            int h = y2 - y1;

            if (w <= 0 || h <= 0)
            {
                throw new ArgumentException(string.Format(
                    CultureInfo.InvariantCulture,
                    "Invalid 'crop' rectangle ({0},{1},{2},{3}) for captured size {4}x{5}: empty region after clamping.",
                    rawX, rawY, rawW, rawH, origW, origH));
            }

            hasCrop = true;
            cropX = x1;
            cropY = y1;
            cropW = w;
            cropH = h;
        }

        private static Dictionary<string, object> BuildCropDict(int x, int y, int width, int height)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["x"] = x;
            d["y"] = y;
            d["width"] = width;
            d["height"] = height;
            return d;
        }

        private static void CropBitmapSafe(ref Bitmap bmp, int cropX, int cropY, int cropW, int cropH)
        {
            if (bmp == null) return;
            Bitmap cropped = bmp.Clone(new Rectangle(cropX, cropY, cropW, cropH), bmp.PixelFormat);
            bmp.Dispose();
            bmp = cropped;
        }

        private static ImageCodecInfo FindImageEncoder(ImageFormat format)
        {
            ImageCodecInfo[] codecs = ImageCodecInfo.GetImageEncoders();
            for (int i = 0; i < codecs.Length; i++)
            {
                if (codecs[i].FormatID == format.Guid)
                {
                    return codecs[i];
                }
            }
            return null;
        }

        private static byte[] EncodeJpegToBytes(Bitmap bmp, ImageCodecInfo jpegCodec, long quality)
        {
            using (MemoryStream ms = new MemoryStream())
            using (EncoderParameters encParams = new EncoderParameters(1))
            using (EncoderParameter qualParam = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality))
            {
                encParams.Param[0] = qualParam;
                bmp.Save(ms, jpegCodec, encParams);
                return ms.ToArray();
            }
        }

        private static byte[] EncodeAdaptiveJpegInMemory(
            Bitmap bmp,
            ImageCodecInfo jpegCodec,
            long maxInlineBytes,
            long initialQuality,
            out long usedQuality,
            out int resizedMaxSide)
        {
            const long MIN_AUTO_QUALITY = 72L;
            const int MIN_AUTO_MAX_SIDE = 1280;

            usedQuality = (initialQuality >= 30L && initialQuality <= 95L) ? initialQuality : 80L;
            resizedMaxSide = 0;

            // Step 0: full resolution at requested/default quality (80)
            byte[] bestBytes = EncodeJpegToBytes(bmp, jpegCodec, usedQuality);
            if (bestBytes.Length <= maxInlineBytes)
            {
                return bestBytes;
            }

            int maxDim = Math.Max(bmp.Width, bmp.Height);

            // Step 1 & 2: if larger than 1280px, scale to 1280px at initial quality, then floor quality 72
            if (maxDim > MIN_AUTO_MAX_SIDE)
            {
                using (Bitmap resized1280 = ResizeBitmapMaxLongSide(bmp, MIN_AUTO_MAX_SIDE))
                {
                    if (resized1280 != null)
                    {
                        byte[] r1280Initial = EncodeJpegToBytes(resized1280, jpegCodec, usedQuality);
                        if (r1280Initial.Length < bestBytes.Length)
                        {
                            bestBytes = r1280Initial;
                            resizedMaxSide = MIN_AUTO_MAX_SIDE;
                        }
                        if (bestBytes.Length <= maxInlineBytes)
                        {
                            return bestBytes;
                        }

                        if (usedQuality > MIN_AUTO_QUALITY)
                        {
                            byte[] r1280Q72 = EncodeJpegToBytes(resized1280, jpegCodec, MIN_AUTO_QUALITY);
                            if (r1280Q72.Length < bestBytes.Length)
                            {
                                bestBytes = r1280Q72;
                                usedQuality = MIN_AUTO_QUALITY;
                                resizedMaxSide = MIN_AUTO_MAX_SIDE;
                            }
                        }
                    }
                }
            }
            else if (usedQuality > MIN_AUTO_QUALITY)
            {
                // Original <= 1280px: never downscale below 1280px; try floor quality 72
                byte[] q72Bytes = EncodeJpegToBytes(bmp, jpegCodec, MIN_AUTO_QUALITY);
                if (q72Bytes.Length < bestBytes.Length)
                {
                    bestBytes = q72Bytes;
                    usedQuality = MIN_AUTO_QUALITY;
                }
            }

            return bestBytes;
        }

        internal static string GetLatestShotPath()
        {
            return Path.Combine(Path.GetTempPath(), "computer_use_shots", "latest.jpg").Replace('\\', '/');
        }

        internal static void ClearLatestShot()
        {
            try
            {
                string latestPath = Path.Combine(Path.GetTempPath(), "computer_use_shots", "latest.jpg");
                if (File.Exists(latestPath))
                {
                    File.Delete(latestPath);
                }
            }
            catch
            {
            }
        }

        internal static void WriteLatestShotAtomic(byte[] bytes)
        {
            if (bytes == null || bytes.Length == 0) return;
            try
            {
                string dir = Path.Combine(Path.GetTempPath(), "computer_use_shots");
                if (!Directory.Exists(dir))
                {
                    Directory.CreateDirectory(dir);
                }
                string latestPath = Path.Combine(dir, "latest.jpg");
                string tmpPath = Path.Combine(dir, "latest.jpg.tmp");
                File.WriteAllBytes(tmpPath, bytes);
                if (File.Exists(latestPath))
                {
                    try
                    {
                        File.Replace(tmpPath, latestPath, null, true);
                    }
                    catch
                    {
                        File.Delete(latestPath);
                        File.Move(tmpPath, latestPath);
                    }
                }
                else
                {
                    File.Move(tmpPath, latestPath);
                }
            }
            catch
            {
            }
        }

        private static string SaveScreenshotAdaptive(
            Bitmap bmp,
            string targetPath,
            bool hasExplicitPngOutPath,
            bool returnCompressedIfNeeded,
            long maxInlineBytes,
            long jpegQuality,
            Dictionary<string, object> targetDict,
            out long writtenBytes,
            out string encoderLabel,
            long inlineBase64MaxBytes = InlineBase64ThresholdBytes)
        {
            writtenBytes = 0L;
            encoderLabel = "gdiplus_png_bitblt";

            if (bmp == null || string.IsNullOrEmpty(targetPath))
            {
                return targetPath;
            }

            // Inline-first JPEG in memory when return_compressed_if_needed=true and no explicit .png out_path
            if (returnCompressedIfNeeded && !hasExplicitPngOutPath)
            {
                ImageCodecInfo jpegCodec = FindImageEncoder(ImageFormat.Jpeg);
                if (jpegCodec != null)
                {
                    string ext = Path.GetExtension(targetPath);
                    string finalPath = targetPath;
                    if (string.IsNullOrEmpty(ext))
                    {
                        finalPath = targetPath + ".jpg";
                    }
                    else if (!string.Equals(ext, ".jpg", StringComparison.OrdinalIgnoreCase) &&
                             !string.Equals(ext, ".jpeg", StringComparison.OrdinalIgnoreCase))
                    {
                        finalPath = Path.ChangeExtension(targetPath, ".jpg");
                    }

                    long usedQuality;
                    int resizedMaxSide;
                    byte[] bestBytes = EncodeAdaptiveJpegInMemory(
                        bmp,
                        jpegCodec,
                        maxInlineBytes,
                        jpegQuality,
                        out usedQuality,
                        out resizedMaxSide);

                    File.WriteAllBytes(finalPath, bestBytes);
                    WriteLatestShotAtomic(bestBytes);
                    writtenBytes = (long)bestBytes.Length;
                    encoderLabel = "gdiplus_jpeg_memory";

                    if (targetDict != null)
                    {
                        string normFinalPath = Path.GetFullPath(finalPath).Replace('\\', '/');
                        targetDict["latest_shot"] = GetLatestShotPath();
                        targetDict["compressed_file_path"] = normFinalPath;
                        targetDict["compressed_mime_type"] = "image/jpeg";
                        targetDict["compressed_size_bytes"] = writtenBytes;
                        targetDict["compressed_quality"] = usedQuality;
                        if (resizedMaxSide > 0)
                        {
                            targetDict["compressed_resized_max_side"] = resizedMaxSide;
                        }
                        targetDict["inline_image_bytes"] = writtenBytes;
                        if (writtenBytes <= inlineBase64MaxBytes)
                        {
                            targetDict["inline_image_mime"] = "image/jpeg";
                            targetDict["inline_image_included"] = true;
                            targetDict["inline_image_base64"] = Convert.ToBase64String(bestBytes);
                        }
                        else
                        {
                            targetDict["inline_image_included"] = false;
                        }
                    }

                    return finalPath;
                }
            }

            // Standard PNG save path (explicit .png out_path or return_compressed_if_needed=false)
            bmp.Save(targetPath, ImageFormat.Png);
            try
            {
                if (File.Exists(targetPath))
                {
                    writtenBytes = new FileInfo(targetPath).Length;
                }
            }
            catch { }

            if (returnCompressedIfNeeded)
            {
                if (writtenBytes > 0L && writtenBytes <= maxInlineBytes && targetDict != null)
                {
                    try
                    {
                        byte[] pngBytes = File.ReadAllBytes(targetPath);
                        WriteLatestShotAtomic(pngBytes);
                        targetDict["latest_shot"] = GetLatestShotPath();
                        targetDict["inline_image_bytes"] = (long)pngBytes.Length;
                        if ((long)pngBytes.Length <= inlineBase64MaxBytes)
                        {
                            targetDict["inline_image_mime"] = "image/png";
                            targetDict["inline_image_included"] = true;
                            targetDict["inline_image_base64"] = Convert.ToBase64String(pngBytes);
                        }
                        else
                        {
                            targetDict["inline_image_included"] = false;
                        }
                    }
                    catch { }
                }
                else
                {
                    TryCompressScreenshotIfNeeded(bmp, targetPath, true, maxInlineBytes, jpegQuality, targetDict, inlineBase64MaxBytes);
                    if (targetDict == null || !targetDict.ContainsKey("latest_shot"))
                    {
                        try
                        {
                            if (File.Exists(targetPath))
                            {
                                byte[] pngBytes = File.ReadAllBytes(targetPath);
                                WriteLatestShotAtomic(pngBytes);
                                if (targetDict != null)
                                {
                                    targetDict["latest_shot"] = GetLatestShotPath();
                                }
                            }
                        }
                        catch { }
                    }
                }
            }
            else
            {
                try
                {
                    if (File.Exists(targetPath))
                    {
                        byte[] pngBytes = File.ReadAllBytes(targetPath);
                        WriteLatestShotAtomic(pngBytes);
                        if (targetDict != null)
                        {
                            targetDict["latest_shot"] = GetLatestShotPath();
                        }
                    }
                }
                catch { }
            }

            return targetPath;
        }

        private static Bitmap ResizeBitmapMaxLongSide(Bitmap src, int maxLongSide)
        {
            if (src == null) return null;
            int w = src.Width;
            int h = src.Height;
            int maxDim = Math.Max(w, h);
            if (maxDim <= maxLongSide || maxLongSide <= 0) return null;
            double scale = (double)maxLongSide / (double)maxDim;
            int newW = Math.Max(1, (int)Math.Round(w * scale));
            int newH = Math.Max(1, (int)Math.Round(h * scale));
            Bitmap dst = new Bitmap(newW, newH, PixelFormat.Format24bppRgb);
            using (Graphics g = Graphics.FromImage(dst))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.SmoothingMode = SmoothingMode.HighQuality;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                g.DrawImage(src, 0, 0, newW, newH);
            }
            return dst;
        }

        private static void TryCompressScreenshotIfNeeded(
            Bitmap bmp,
            string pngPath,
            bool returnCompressedIfNeeded,
            long maxInlineBytes,
            long jpegQuality,
            Dictionary<string, object> targetDict,
            long inlineBase64MaxBytes = InlineBase64ThresholdBytes)
        {
            if (!returnCompressedIfNeeded || bmp == null || string.IsNullOrEmpty(pngPath) || targetDict == null)
            {
                return;
            }
            FileInfo pngInfo = new FileInfo(pngPath);
            if (!pngInfo.Exists || pngInfo.Length <= maxInlineBytes)
            {
                return;
            }
            ImageCodecInfo jpegCodec = FindImageEncoder(ImageFormat.Jpeg);
            if (jpegCodec == null)
            {
                return;
            }

            long usedQuality;
            int resizedMaxSide;
            byte[] bestBytes = EncodeAdaptiveJpegInMemory(
                bmp,
                jpegCodec,
                maxInlineBytes,
                jpegQuality,
                out usedQuality,
                out resizedMaxSide);

            string jpegPath = pngPath + ".inline.jpg";
            File.WriteAllBytes(jpegPath, bestBytes);
            WriteLatestShotAtomic(bestBytes);
            long bestLen = (long)bestBytes.Length;

            targetDict["latest_shot"] = GetLatestShotPath();
            targetDict["compressed_file_path"] = Path.GetFullPath(jpegPath).Replace('\\', '/');
            targetDict["compressed_mime_type"] = "image/jpeg";
            targetDict["compressed_size_bytes"] = bestLen;
            targetDict["compressed_quality"] = usedQuality;
            if (resizedMaxSide > 0)
            {
                targetDict["compressed_resized_max_side"] = resizedMaxSide;
            }
            targetDict["inline_image_bytes"] = bestLen;
            if (bestLen <= inlineBase64MaxBytes)
            {
                targetDict["inline_image_mime"] = "image/jpeg";
                targetDict["inline_image_included"] = true;
                targetDict["inline_image_base64"] = Convert.ToBase64String(bestBytes);
            }
            else
            {
                targetDict["inline_image_included"] = false;
            }
        }

        private static bool HasExplicitGridStep(Dictionary<string, object> p)
        {
            if (p == null || !p.ContainsKey("grid_step") || p["grid_step"] == null)
            {
                return false;
            }
            int parsed;
            return int.TryParse(p["grid_step"].ToString().Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed);
        }

        private static int ResolveEffectiveGridStep(int baseStep, bool hasExplicitStep, bool hasCrop, int width, int height)
        {
            if (!hasExplicitStep && (hasCrop || width <= 500 || height <= 400))
            {
                return 25;
            }
            return baseStep;
        }

        private static int FirstMultipleAtOrAfter(int start, int step)
        {
            int rem = start % step;
            if (rem == 0) return start;
            if (rem > 0) return start + (step - rem);
            return start - rem;
        }

        private static void DrawCoordinateGridOverlay(Bitmap bmp, int gridStep)
        {
            DrawCoordinateGridOverlay(bmp, gridStep, "edges", 0, 0);
        }

        private static void DrawCoordinateGridOverlay(Bitmap bmp, int gridStep, string gridLabels, int originX, int originY)
        {
            if (bmp == null) return;
            int w = bmp.Width;
            int h = bmp.Height;
            bool fineGrid = (gridStep <= 30);
            int subStep = fineGrid ? 5 : (gridStep >= 20 ? (gridStep / 2) : 0);
            string mode = NormalizeGridLabels(gridLabels);

            int labelStep;
            if (mode == "minimal")
            {
                labelStep = gridStep * 2;
            }
            else if (gridStep > 25)
            {
                if (gridStep % 25 == 0)
                {
                    labelStep = 25;
                }
                else if (subStep >= 20 && (gridStep % subStep == 0))
                {
                    labelStep = subStep;
                }
                else
                {
                    labelStep = 25;
                }
            }
            else
            {
                labelStep = gridStep;
            }
            bool staggeredTop = (labelStep <= 30);

            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.None;
                g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;

                using (Pen subShadowPen = new Pen(Color.FromArgb(fineGrid ? 14 : 30, 0, 0, 0), 1f))
                using (Pen subPen = new Pen(Color.FromArgb(fineGrid ? 42 : 65, 0, 200, 235), 1f))
                using (Pen mainShadowPen = new Pen(Color.FromArgb(65, 0, 0, 0), 1.5f))
                using (Pen mainPen = new Pen(Color.FromArgb(135, 255, 50, 80), 1f))
                using (Pen minorTickPen = new Pen(Color.FromArgb(150, 255, 240, 110), 1f))
                using (Pen tickPen = new Pen(Color.FromArgb(210, 255, 240, 110), 1f))
                using (Brush edgeBgBrush = new SolidBrush(Color.FromArgb(115, 15, 23, 42)))
                using (Brush rulerTextBrush = new SolidBrush(Color.FromArgb(225, 255, 240, 110)))
                using (Font rulerFont = new Font("Consolas", (fineGrid || labelStep <= 30) ? 6.5f : 7f, FontStyle.Bold))
                {
                    subPen.DashStyle = DashStyle.Dash;

                    if (subStep > 0)
                    {
                        for (int gx = FirstMultipleAtOrAfter(originX, subStep); gx < originX + w; gx += subStep)
                        {
                            if (gx % gridStep == 0) continue;
                            int px = gx - originX;
                            if (px <= 0 || px >= w) continue;
                            g.DrawLine(subShadowPen, px, 0, px, h);
                            g.DrawLine(subPen, px, 0, px, h);
                        }
                        for (int gy = FirstMultipleAtOrAfter(originY, subStep); gy < originY + h; gy += subStep)
                        {
                            if (gy % gridStep == 0) continue;
                            int py = gy - originY;
                            if (py <= 0 || py >= h) continue;
                            g.DrawLine(subShadowPen, 0, py, w, py);
                            g.DrawLine(subPen, 0, py, w, py);
                        }
                    }

                    for (int gx = FirstMultipleAtOrAfter(originX, gridStep); gx < originX + w; gx += gridStep)
                    {
                        int px = gx - originX;
                        if (px <= 0 || px >= w) continue;
                        g.DrawLine(mainShadowPen, px, 0, px, h);
                        g.DrawLine(mainPen, px, 0, px, h);
                    }
                    for (int gy = FirstMultipleAtOrAfter(originY, gridStep); gy < originY + h; gy += gridStep)
                    {
                        int py = gy - originY;
                        if (py <= 0 || py >= h) continue;
                        g.DrawLine(mainShadowPen, 0, py, w, py);
                        g.DrawLine(mainPen, 0, py, w, py);
                    }

                    if (mode == "none")
                    {
                        return;
                    }

                    if (fineGrid)
                    {
                        for (int gx = FirstMultipleAtOrAfter(originX, 10); gx < originX + w; gx += 10)
                        {
                            if (gx % gridStep == 0) continue;
                            int px = gx - originX;
                            if (px <= 0 || px >= w) continue;
                            g.DrawLine(minorTickPen, px, 0, px, 3);
                        }
                        for (int gy = FirstMultipleAtOrAfter(originY, 10); gy < originY + h; gy += 10)
                        {
                            if (gy % gridStep == 0) continue;
                            int py = gy - originY;
                            if (py <= 0 || py >= h) continue;
                            g.DrawLine(minorTickPen, 0, py, 3, py);
                        }
                    }

                    int lastTopRight = 0;
                    int[] lastTopRightRows = new int[] { 0, 0 };
                    int topRightEdgeBottom = 0;

                    if (originX != 0 || originY != 0)
                    {
                        string originLbl = originX.ToString(CultureInfo.InvariantCulture) + "," + originY.ToString(CultureInfo.InvariantCulture);
                        SizeF oSz = g.MeasureString(originLbl, rulerFont);
                        int obw = (int)Math.Ceiling(oSz.Width) + 2;
                        int obh = (int)Math.Ceiling(oSz.Height);
                        if (obw + 2 < w && obh + 2 < h)
                        {
                            g.FillRectangle(edgeBgBrush, new Rectangle(1, 1, obw, obh));
                            g.DrawString(originLbl, rulerFont, rulerTextBrush, 2, 1);
                            lastTopRight = Math.Max(lastTopRight, 1 + obw);
                            lastTopRightRows[0] = Math.Max(lastTopRightRows[0], 1 + obw);
                            if (1 + obw > w - 38)
                            {
                                topRightEdgeBottom = Math.Max(topRightEdgeBottom, 1 + obh);
                            }
                        }
                    }

                    int topLabelIdx = 0;
                    for (int gx = FirstMultipleAtOrAfter(originX, labelStep); gx < originX + w; gx += labelStep)
                    {
                        int px = gx - originX;
                        if (px <= 0 || px >= w) continue;
                        bool isMajorX = (gx % gridStep == 0);
                        g.DrawLine(isMajorX ? tickPen : minorTickPen, px, 0, px, isMajorX ? 5 : 4);

                        string lbl = gx.ToString(CultureInfo.InvariantCulture);
                        SizeF sz = g.MeasureString(lbl, rulerFont);
                        int bw = (int)Math.Ceiling(sz.Width) + 2;
                        int bh = (int)Math.Ceiling(sz.Height);
                        int bx = Math.Max(1, Math.Min(w - bw - 1, px - (bw / 2)));

                        if (staggeredTop)
                        {
                            int preferredRow = (topLabelIdx & 1);
                            topLabelIdx++;
                            bool nearRightEdge = (bx + bw > w - 38);
                            int chosenRow = -1;
                            if (nearRightEdge)
                            {
                                if (bx > lastTopRightRows[0] + 1)
                                {
                                    chosenRow = 0;
                                }
                                else if (bx > lastTopRightRows[1] + 1)
                                {
                                    chosenRow = 1;
                                }
                            }
                            else if (bx > lastTopRightRows[preferredRow] + 1)
                            {
                                chosenRow = preferredRow;
                            }
                            else if (bx > lastTopRightRows[1 - preferredRow] + 1)
                            {
                                chosenRow = 1 - preferredRow;
                            }
                            if (chosenRow < 0) continue;

                            int rowY = (chosenRow == 0) ? 1 : Math.Min(h - bh - 1, 1 + bh);
                            g.FillRectangle(edgeBgBrush, new Rectangle(bx, rowY, bw, bh));
                            g.DrawString(lbl, rulerFont, rulerTextBrush, bx + 1, rowY);
                            lastTopRightRows[chosenRow] = bx + bw;
                            if (nearRightEdge)
                            {
                                topRightEdgeBottom = Math.Max(topRightEdgeBottom, rowY + bh);
                            }
                        }
                        else
                        {
                            int by = 1;
                            if (bx <= lastTopRight + 2) continue;

                            g.FillRectangle(edgeBgBrush, new Rectangle(bx, by, bw, bh));
                            g.DrawString(lbl, rulerFont, rulerTextBrush, bx + 1, by);
                            lastTopRight = bx + bw;
                            if (bx + bw > w - 38)
                            {
                                topRightEdgeBottom = Math.Max(topRightEdgeBottom, by + bh);
                            }
                        }
                    }

                    int lastRightBottom = topRightEdgeBottom;
                    for (int gy = FirstMultipleAtOrAfter(originY, labelStep); gy < originY + h; gy += labelStep)
                    {
                        int py = gy - originY;
                        if (py <= 0 || py >= h) continue;
                        bool isMajorY = (gy % gridStep == 0);
                        int tickLen = isMajorY ? 6 : 4;

                        // Left edge: ONLY subtle edge ticks (x = 0..6px), NO labels covering left-margin content
                        g.DrawLine(isMajorY ? tickPen : minorTickPen, 0, py, tickLen, py);

                        // Right edge: tick + semi-transparent Y label aligned to the right margin
                        g.DrawLine(isMajorY ? tickPen : minorTickPen, Math.Max(0, w - tickLen), py, w - 1, py);

                        string lbl = gy.ToString(CultureInfo.InvariantCulture);
                        SizeF sz = g.MeasureString(lbl, rulerFont);
                        int bw = (int)Math.Ceiling(sz.Width) + 2;
                        int bh = (int)Math.Ceiling(sz.Height);
                        int bx = Math.Max(1, w - bw - 6);
                        int by = Math.Max(1, Math.Min(h - bh - 1, py - (bh / 2)));
                        if (by <= lastRightBottom + 1)
                        {
                            continue;
                        }

                        g.FillRectangle(edgeBgBrush, new Rectangle(bx, by, bw, bh));
                        g.DrawString(lbl, rulerFont, rulerTextBrush, bx + 1, by);
                        lastRightBottom = by + bh;
                    }
                }
            }
        }



        // ====================================================================
        // 10. cu_observe (Core OS Vision Native in C# - Zero PowerShell)
        // ====================================================================
        private Dictionary<string, object> HandleObserve(Dictionary<string, object> p)
        {
            Stopwatch totalSw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            bool excludeHarness = GetExcludeHarnessParam(p, true);
            bool withUrl = GetBoolParam(p, "with_url", true);
            bool withTabs = GetBoolParam(p, "with_tabs", true);
            bool withCom = GetBoolParam(p, "with_com", true);
            bool withScreens = GetBoolParam(p, "with_screens", false);
            bool includeShell = GetBoolParam(p, "include_shell", false);
            bool includeUntitled = GetBoolParam(p, "include_untitled", false);
            string outDir = GetStringParam(p, "out_dir", "").Trim();

            List<Dictionary<string, object>> errors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
            HashSet<uint> loggedPidErrors = new HashSet<uint>();
            HashSet<long> loggedDwmErrors = new HashSet<long>();

            string desktopNote = "";
            List<Dictionary<string, object>> monitors = null;
            List<Dictionary<string, object>> allZWindows = new List<Dictionary<string, object>>();
            IntPtr fgHwnd = IntPtr.Zero;
            IntPtr desktopHwnd = includeShell ? FindDesktopWindowHwnd() : IntPtr.Zero;
            Dictionary<string, object> foregroundWindow = null;

            Stopwatch winSw = Stopwatch.StartNew();
            using (InteractiveDesktopScope desk = new InteractiveDesktopScope(errors, diagnostics, false))
            {
                desktopNote = desk.Note;
                monitors = EnumerateMonitors(errors);
                fgHwnd = NativeMethods.GetForegroundWindow();

                NativeMethods.EnumWindowsProc enumCb = delegate(IntPtr hWnd, IntPtr lParam)
                {
                    if (!NativeMethods.IsWindowVisible(hWnd))
                    {
                        return true;
                    }
                    string className = NativeMethods.GetWindowClass(hWnd);
                    bool isShellSurface =
                        string.Equals(className, "Shell_TrayWnd", StringComparison.Ordinal) ||
                        string.Equals(className, "Shell_SecondaryTrayWnd", StringComparison.Ordinal) ||
                        string.Equals(className, "TopLevelWindowForOverflowXamlIsland", StringComparison.Ordinal) ||
                        string.Equals(className, "NotifyIconOverflowWindow", StringComparison.Ordinal) ||
                        (string.Equals(className, "Progman", StringComparison.Ordinal) && hWnd == desktopHwnd) ||
                        (string.Equals(className, "WorkerW", StringComparison.Ordinal) && hWnd == desktopHwnd);
                    bool isPopupMenu = PopupMenuClasses.Contains(className);
                    if (ShellExcludedClasses.Contains(className) &&
                        !(includeShell && isShellSurface) &&
                        !string.Equals(className, "#32768", StringComparison.Ordinal))
                    {
                        return true;
                    }
                    NativeMethods.RECT rc;
                    if (NativeMethods.GetWindowRect(hWnd, out rc))
                    {
                        int minDim = (includeShell && (isShellSurface || isPopupMenu)) ? 0 : 10;
                        if ((rc.Right - rc.Left) <= minDim || (rc.Bottom - rc.Top) <= minDim)
                        {
                            return true;
                        }
                    }
                    bool hasTitle = NativeMethods.GetWindowTextLength(hWnd) > 0;
                    if (!hasTitle && !includeUntitled && !(includeShell && (isShellSurface || isPopupMenu)))
                    {
                        return true;
                    }

                    Dictionary<string, object> details = BuildDetailedWindowInfo(
                        hWnd, fgHwnd, monitors, errors, loggedPidErrors, loggedDwmErrors);
                    details["is_shell"] = isShellSurface;
                    string title = details["title"].ToString();
                    if (title.Length > 0 || includeUntitled || (includeShell && (isShellSurface || isPopupMenu)))
                    {
                        allZWindows.Add(details);
                    }
                    return true;
                };

                bool enumOk = false;
                if (desk.DesktopHandle != IntPtr.Zero)
                {
                    enumOk = NativeMethods.EnumDesktopWindows(desk.DesktopHandle, enumCb, IntPtr.Zero);
                }
                if (!enumOk)
                {
                    if (desk.DesktopHandle != IntPtr.Zero)
                    {
                        int errEnum = Marshal.GetLastWin32Error();
                        Dictionary<string, object> diag = new Dictionary<string, object>();
                        diag["source"] = "EnumDesktopWindows";
                        diag["error_code"] = errEnum;
                        diag["message"] = string.Format(CultureInfo.InvariantCulture, "EnumDesktopWindows fallback to EnumWindows (Win32 error {0})", errEnum);
                        diagnostics.Add(diag);
                    }
                    NativeMethods.EnumWindows(enumCb, IntPtr.Zero);
                }

                for (int i = 0; i < allZWindows.Count; i++)
                {
                    allZWindows[i]["z_index"] = i;
                    allZWindows[i]["z_order_rank"] = i + 1;
                }

                List<Dictionary<string, object>> occlusionTargets = new List<Dictionary<string, object>>(allZWindows.Count);
                for (int i = 0; i < allZWindows.Count; i++)
                {
                    Dictionary<string, object> w = allZWindows[i];
                    bool isSh = w.ContainsKey("is_shell") && w["is_shell"] is bool && (bool)w["is_shell"];
                    if (isSh)
                    {
                        bool isCl = w.ContainsKey("is_cloaked") && w["is_cloaked"] is bool && (bool)w["is_cloaked"];
                        string st = w.ContainsKey("state") && w["state"] != null ? w["state"].ToString() : "normal";
                        w["visible_pct"] = (isCl || st == "minimized") ? 0.0 : 100.0;
                        w["occluded_by"] = new List<Dictionary<string, object>>();
                        w["occluded_by_topmost"] = null;
                    }
                    else
                    {
                        occlusionTargets.Add(w);
                    }
                }
                ComputeWindowOcclusions(occlusionTargets);

                if (fgHwnd != IntPtr.Zero)
                {
                    long fgInt = fgHwnd.ToInt64();
                    for (int i = 0; i < allZWindows.Count; i++)
                    {
                        if ((long)allZWindows[i]["hwnd_int"] == fgInt)
                        {
                            foregroundWindow = allZWindows[i];
                            break;
                        }
                    }
                    if (foregroundWindow == null && NativeMethods.IsWindow(fgHwnd))
                    {
                        foregroundWindow = BuildDetailedWindowInfo(
                            fgHwnd, fgHwnd, monitors, errors, loggedPidErrors, loggedDwmErrors);
                    }
                }
            }
            winSw.Stop();

            // Apply exclude_harness filter for windows_z_order while preserving full occlusion & foreground_window accuracy
            List<Dictionary<string, object>> zWindows = new List<Dictionary<string, object>>();
            int excludedHarnessCount = 0;
            for (int i = 0; i < allZWindows.Count; i++)
            {
                bool isAg = (bool)allZWindows[i]["is_antigravity"];
                if (excludeHarness && isAg)
                {
                    excludedHarnessCount++;
                    continue;
                }
                zWindows.Add(allZWindows[i]);
            }

            Dictionary<string, object> effectiveTargetWindow = SelectEffectiveTargetWindow(zWindows, excludeHarness);

            List<Dictionary<string, object>> visibleSideBySide = new List<Dictionary<string, object>>();
            for (int i = 0; i < zWindows.Count; i++)
            {
                Dictionary<string, object> w = zWindows[i];
                if (w.ContainsKey("is_shell") && w["is_shell"] is bool && (bool)w["is_shell"]) continue;
                if ((bool)w["is_cloaked"]) continue;
                if (w["state"].ToString() == "minimized") continue;
                Dictionary<string, object> r = (Dictionary<string, object>)w["rect"];
                if ((int)r["width"] > 100 && (int)r["height"] > 100 && Convert.ToDouble(w["visible_pct"], CultureInfo.InvariantCulture) > 0.0)
                {
                    visibleSideBySide.Add(w);
                }
            }

            int refMon = 1;
            if (effectiveTargetWindow != null)
            {
                refMon = (int)effectiveTargetWindow["monitor_index"];
            }
            else if (foregroundWindow != null)
            {
                refMon = (int)foregroundWindow["monitor_index"];
            }

            List<Dictionary<string, object>> sameMonitor = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> otherMonitors = new List<Dictionary<string, object>>();
            for (int i = 0; i < visibleSideBySide.Count; i++)
            {
                if ((int)visibleSideBySide[i]["monitor_index"] == refMon)
                {
                    sameMonitor.Add(visibleSideBySide[i]);
                }
                else
                {
                    otherMonitors.Add(visibleSideBySide[i]);
                }
            }
            Dictionary<string, object> sideBySideGrouped = new Dictionary<string, object>();
            sideBySideGrouped["reference_monitor"] = refMon;
            sideBySideGrouped["same_monitor"] = sameMonitor;
            sideBySideGrouped["other_monitors"] = otherMonitors;

            List<Dictionary<string, object>> fileDialogs = new List<Dictionary<string, object>>();
            for (int i = 0; i < zWindows.Count; i++)
            {
                Dictionary<string, object> w = zWindows[i];
                if ((bool)w["is_dialog"] && !(bool)w["is_cloaked"] && w["state"].ToString() != "minimized")
                {
                    fileDialogs.Add(w);
                }
            }

            // COM Explorer & Office ROT on dedicated STA thread with 900ms timeout
            Stopwatch comSw = Stopwatch.StartNew();
            List<Dictionary<string, object>> rawExplorer = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> officeOpenDocs = new List<Dictionary<string, object>>();
            if (withCom)
            {
                QueryExplorerAndOfficeComSta(900, rawExplorer, officeOpenDocs, errors, diagnostics);
            }
            comSw.Stop();

            List<Dictionary<string, object>> explorerWindows = AggregateExplorerWindows(rawExplorer, zWindows);

            // UIA Browser & Viewer Context (native C# UiaCom, AutoSetFocus = 0)
            Stopwatch ctxSw = Stopwatch.StartNew();
            List<Dictionary<string, object>> candidateWindows = new List<Dictionary<string, object>>();
            HashSet<long> seenHwndInts = new HashSet<long>();
            List<Dictionary<string, object>> seedList = new List<Dictionary<string, object>>();
            if (foregroundWindow != null && (!excludeHarness || !(bool)foregroundWindow["is_antigravity"]))
            {
                seedList.Add(foregroundWindow);
            }
            if (effectiveTargetWindow != null) seedList.Add(effectiveTargetWindow);
            seedList.AddRange(zWindows);

            for (int i = 0; i < seedList.Count; i++)
            {
                Dictionary<string, object> w = seedList[i];
                if (w == null) continue;
                long hInt = (long)w["hwnd_int"];
                string wTitle = w["title"].ToString();
                if (!seenHwndInts.Contains(hInt) && wTitle.Length > 0)
                {
                    seenHwndInts.Add(hInt);
                    candidateWindows.Add(w);
                }
            }

            bool wantUrlUia = withUrl;
            bool wantTabsUia = withUrl || withTabs;
            Dictionary<long, Dictionary<string, object>> uiaResultsMap = new Dictionary<long, Dictionary<string, object>>();
            if (wantUrlUia || wantTabsUia)
            {
                for (int i = 0; i < candidateWindows.Count; i++)
                {
                    Dictionary<string, object> cw = candidateWindows[i];
                    if (cw["category"].ToString() == "browser" && !(bool)cw["is_cloaked"] && cw["state"].ToString() != "minimized")
                    {
                        long hInt = (long)cw["hwnd_int"];
                        Dictionary<string, object> uRes = InspectBrowserWindowUia(new IntPtr(hInt), wantUrlUia, wantTabsUia, errors);
                        uiaResultsMap[hInt] = uRes;
                    }
                }
            }

            List<Dictionary<string, object>> browserAndViewerContext = new List<Dictionary<string, object>>();
            for (int i = 0; i < candidateWindows.Count; i++)
            {
                Dictionary<string, object> cw = candidateWindows[i];
                string cat = cw["category"].ToString();
                if (cat == "browser" || cat == "pdf_viewer" || cat == "editor" || cat == "office" || cat == "file_dialog")
                {
                    Dictionary<string, object> uiaRes = null;
                    if (cat == "browser")
                    {
                        uiaResultsMap.TryGetValue((long)cw["hwnd_int"], out uiaRes);
                    }
                    browserAndViewerContext.Add(InferBrowserOrViewerContext(cw, wantUrlUia, wantTabsUia, uiaRes));
                }
            }
            ctxSw.Stop();

            // Title candidate extraction & immediate local resolution (window_title_path, office_com, explorer_selected, explorer_folder)
            Stopwatch resSw = Stopwatch.StartNew();
            List<Dictionary<string, object>> candidateTitles = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> resolvedDocuments = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> unresolvedCandidates = new List<Dictionary<string, object>>();
            ResolveImmediateOpenDocumentPaths(
                zWindows,
                effectiveTargetWindow,
                explorerWindows,
                officeOpenDocs,
                candidateTitles,
                resolvedDocuments,
                unresolvedCandidates);
            resSw.Stop();

            Dictionary<string, object> tier3Screens = null;
            if (withScreens)
            {
                Dictionary<string, object> scrParams = new Dictionary<string, object>();
                scrParams["scope"] = "all";
                scrParams["draw_grid"] = false;
                if (outDir.Length > 0) scrParams["out_dir"] = outDir;
                tier3Screens = CaptureMultiMonitorScreens(scrParams, "all", Stopwatch.StartNew());
                if (tier3Screens.ContainsKey("errors") && tier3Screens["errors"] is List<Dictionary<string, object>>)
                {
                    List<Dictionary<string, object>> sErrs = (List<Dictionary<string, object>>)tier3Screens["errors"];
                    errors.AddRange(sErrs);
                }
            }

            totalSw.Stop();

            Dictionary<string, object> timings = new Dictionary<string, object>();
            timings["windows_enum_ms"] = Math.Round(winSw.Elapsed.TotalMilliseconds, 2);
            timings["explorer_office_com_ms"] = Math.Round(comSw.Elapsed.TotalMilliseconds, 2);
            timings["browser_viewer_ctx_ms"] = Math.Round(ctxSw.Elapsed.TotalMilliseconds, 2);
            timings["path_resolve_ms"] = Math.Round(resSw.Elapsed.TotalMilliseconds, 2);
            timings["total_ms"] = Math.Round(totalSw.Elapsed.TotalMilliseconds, 2);

            Dictionary<string, object> summaryData = new Dictionary<string, object>();
            summaryData["timing_ms"] = timings;
            summaryData["foreground_window"] = foregroundWindow;
            summaryData["effective_target_window"] = effectiveTargetWindow;
            summaryData["resolved_documents"] = resolvedDocuments;
            summaryData["monitors"] = monitors;
            string summary = GenerateObserveSummary(summaryData);

            List<string> compactZOrder = new List<string>(zWindows.Count);
            for (int i = 0; i < zWindows.Count; i++)
            {
                compactZOrder.Add(FormatWindowZLine(zWindows[i]));
            }

            Dictionary<string, object> payload = new Dictionary<string, object>();
            payload["ok"] = true;
            payload["timestamp"] = DateTimeOffset.Now.ToString("yyyy-MM-ddTHH:mm:sszzz", CultureInfo.InvariantCulture);
            payload["dpi_mode"] = _dpiModeLabel;
            if (!string.IsNullOrEmpty(desktopNote)) payload["desktop_attachment"] = desktopNote;
            payload["exclude_harness"] = excludeHarness;
            payload["auto_set_focus"] = _hasUia2 ? UiaCom.GetAutoSetFocus(_uia2) : -1;
            payload["focus_stolen"] = false;
            payload["duration_ms"] = totalSw.ElapsedMilliseconds;
            payload["timing_ms"] = timings;
            payload["monitors"] = CompactMonitorsList(monitors);
            if (foregroundWindow != null) payload["foreground_window"] = CompactWindowObject(foregroundWindow);
            if (effectiveTargetWindow != null) payload["effective_target_window"] = CompactWindowObject(effectiveTargetWindow);

            if (visibleSideBySide.Count > 0)
            {
                List<string> compactSideBySide = new List<string>(visibleSideBySide.Count);
                for (int i = 0; i < visibleSideBySide.Count; i++)
                {
                    compactSideBySide.Add(FormatWindowZLine(visibleSideBySide[i]));
                }
                payload["visible_side_by_side_windows"] = compactSideBySide;

                Dictionary<string, object> compactByMon = new Dictionary<string, object>();
                compactByMon["reference_monitor"] = refMon;
                if (sameMonitor.Count > 0)
                {
                    List<string> sameLines = new List<string>(sameMonitor.Count);
                    for (int i = 0; i < sameMonitor.Count; i++) sameLines.Add(FormatWindowZLine(sameMonitor[i]));
                    compactByMon["same_monitor"] = sameLines;
                }
                if (otherMonitors.Count > 0)
                {
                    List<string> otherLines = new List<string>(otherMonitors.Count);
                    for (int i = 0; i < otherMonitors.Count; i++) otherLines.Add(FormatWindowZLine(otherMonitors[i]));
                    compactByMon["other_monitors"] = otherLines;
                }
                payload["visible_side_by_side_by_monitor"] = compactByMon;
            }

            if (fileDialogs.Count > 0)
            {
                List<Dictionary<string, object>> compactDialogs = new List<Dictionary<string, object>>(fileDialogs.Count);
                for (int i = 0; i < fileDialogs.Count; i++) compactDialogs.Add(CompactWindowObject(fileDialogs[i]));
                payload["file_dialogs"] = compactDialogs;
            }

            payload["windows_schema"] = "z|hwnd|proc|title|vis%|rect|flags";
            payload["windows_z_order"] = compactZOrder;

            if (explorerWindows.Count > 0) payload["explorer_windows"] = explorerWindows;
            if (officeOpenDocs.Count > 0) payload["office_open_docs"] = officeOpenDocs;
            if (browserAndViewerContext.Count > 0) payload["browser_and_viewer_context"] = browserAndViewerContext;
            if (candidateTitles.Count > 0) payload["candidate_titles"] = candidateTitles;
            if (resolvedDocuments.Count > 0) payload["resolved_documents"] = resolvedDocuments;
            if (unresolvedCandidates.Count > 0) payload["unresolved_candidates"] = unresolvedCandidates;
            List<string> matchedRecipes = ComScriptEngine.MatchRecipesForWindows(zWindows);
            if (matchedRecipes != null && matchedRecipes.Count > 0)
            {
                payload["matched_recipes"] = matchedRecipes;
            }
            if (tier3Screens != null) payload["tier3_screens"] = tier3Screens;
            if (diagnostics.Count > 0) payload["diagnostics"] = diagnostics;
            if (errors.Count > 0) payload["errors"] = errors;
            payload["summary"] = summary;
            return payload;
        }

        private static List<string> CompactMonitorsList(List<Dictionary<string, object>> monitors)
        {
            List<string> list = new List<string>();
            if (monitors == null) return list;
            for (int i = 0; i < monitors.Count; i++)
            {
                Dictionary<string, object> mon = monitors[i];
                Dictionary<string, object> r = (Dictionary<string, object>)mon["physical_rect"];
                int left = (int)r["left"];
                int top = (int)r["top"];
                int w = (int)r["width"];
                int h = (int)r["height"];
                int scalingPct = (int)mon["scaling_pct"];
                double scale = scalingPct / 100.0;
                bool isPrimary = (bool)mon["is_primary"];
                string signX = left >= 0 ? "+" : "";
                string signY = top >= 0 ? "+" : "";
                string item = string.Format(
                    CultureInfo.InvariantCulture,
                    "m{0}|{1}x{2}{3}{4}{5}{6}|{7}",
                    i,
                    w, h,
                    signX, left,
                    signY, top,
                    scale.ToString("0.0#", CultureInfo.InvariantCulture));
                if (isPrimary) item += "|primary";
                list.Add(item);
            }
            return list;
        }

        private static string FormatWindowZLine(Dictionary<string, object> w)
        {
            Dictionary<string, object> r = (Dictionary<string, object>)w["rect"];
            string rectStr = string.Format(
                CultureInfo.InvariantCulture,
                "{0},{1},{2},{3}",
                (int)r["left"], (int)r["top"], (int)r["width"], (int)r["height"]);
            double visPct = Convert.ToDouble(w["visible_pct"], CultureInfo.InvariantCulture);
            string visStr = visPct.ToString("0.#", CultureInfo.InvariantCulture) + "%";

            List<string> flags = new List<string>();
            if ((bool)w["is_foreground"]) flags.Add("fg");
            string st = w["state"].ToString();
            if (st == "minimized") flags.Add("min");
            else if (st == "maximized") flags.Add("max");
            if ((bool)w["is_antigravity"]) flags.Add("ag");
            if ((bool)w["is_dialog"]) flags.Add("dlg");
            if ((bool)w["is_cloaked"]) flags.Add("cloaked");
            bool isShell = w.ContainsKey("is_shell") && w["is_shell"] is bool && (bool)w["is_shell"];
            if (isShell) flags.Add("shell");
            string flagsStr = string.Join(",", flags.ToArray());

            string titleStr = w.ContainsKey("title") && w["title"] != null ? w["title"].ToString() : "";
            string classStr = w.ContainsKey("class_name") && w["class_name"] != null ? w["class_name"].ToString() : "";
            string displayTitle = titleStr;
            if (displayTitle.Length == 0 && classStr.Length > 0)
            {
                displayTitle = "[" + classStr + "]";
            }
            else if (isShell && classStr.Length > 0 && displayTitle.IndexOf(classStr, StringComparison.OrdinalIgnoreCase) < 0)
            {
                displayTitle = displayTitle + " [" + classStr + "]";
            }

            string line = string.Format(
                CultureInfo.InvariantCulture,
                "{0}|{1}|{2}|{3}|{4}|{5}",
                w["z_index"],
                w["hwnd"],
                SanitizePipe(w["process_name"].ToString()),
                SanitizePipe(displayTitle),
                visStr,
                rectStr);
            if (flagsStr.Length > 0)
            {
                line += "|" + flagsStr;
            }
            return line;
        }

        private static Dictionary<string, object> CompactWindowObject(Dictionary<string, object> w)
        {
            Dictionary<string, object> c = new Dictionary<string, object>();
            c["hwnd"] = w["hwnd"];
            c["pid"] = w["pid"];
            string procName = w.ContainsKey("process_name") && w["process_name"] != null ? w["process_name"].ToString() : "";
            string title = w.ContainsKey("title") && w["title"] != null ? w["title"].ToString() : "";
            string cat = w.ContainsKey("category") && w["category"] != null ? w["category"].ToString() : "";
            string state = w.ContainsKey("state") && w["state"] != null ? w["state"].ToString() : "normal";

            if (procName.Length > 0) c["process_name"] = procName;
            if (title.Length > 0) c["title"] = title;
            if (cat.Length > 0) c["category"] = cat;
            c["state"] = state;
            if (w.ContainsKey("z_index")) c["z_index"] = w["z_index"];
            c["monitor_index"] = w["monitor_index"];
            c["visible_pct"] = w["visible_pct"];
            Dictionary<string, object> r = (Dictionary<string, object>)w["rect"];
            c["rect"] = string.Format(
                CultureInfo.InvariantCulture,
                "{0},{1},{2},{3}",
                (int)r["left"], (int)r["top"], (int)r["width"], (int)r["height"]);
            if ((bool)w["is_foreground"]) c["is_foreground"] = true;
            if ((bool)w["is_antigravity"]) c["is_antigravity"] = true;
            if ((bool)w["is_dialog"]) c["is_dialog"] = true;
            if ((bool)w["is_cloaked"]) c["is_cloaked"] = true;
            if (w.ContainsKey("resolved_path") && w["resolved_path"] != null && w["resolved_path"].ToString().Length > 0)
            {
                c["resolved_path"] = w["resolved_path"];
            }
            if (w.ContainsKey("resolution_source") && w["resolution_source"] != null && w["resolution_source"].ToString().Length > 0)
            {
                c["resolution_source"] = w["resolution_source"];
            }
            return c;
        }

        private static Dictionary<string, object> SelectEffectiveTargetWindow(List<Dictionary<string, object>> zWindows, bool excludeHarness)
        {
            List<Dictionary<string, object>> candidates = new List<Dictionary<string, object>>();
            for (int i = 0; i < zWindows.Count; i++)
            {
                Dictionary<string, object> w = zWindows[i];
                if (w.ContainsKey("is_shell") && w["is_shell"] is bool && (bool)w["is_shell"]) continue;
                if (excludeHarness && (bool)w["is_antigravity"]) continue;
                if ((bool)w["is_cloaked"]) continue;
                if (w["state"].ToString() == "minimized") continue;
                if (w["title"].ToString().Length == 0) continue;
                candidates.Add(w);
            }

            for (int i = 0; i < candidates.Count; i++)
            {
                Dictionary<string, object> w = candidates[i];
                Dictionary<string, object> r = (Dictionary<string, object>)w["rect"];
                double vis = Convert.ToDouble(w["visible_pct"], CultureInfo.InvariantCulture);
                if ((int)r["width"] >= 300 && (int)r["height"] >= 200 && vis >= 15.0) return w;
            }
            for (int i = 0; i < candidates.Count; i++)
            {
                Dictionary<string, object> w = candidates[i];
                Dictionary<string, object> r = (Dictionary<string, object>)w["rect"];
                double vis = Convert.ToDouble(w["visible_pct"], CultureInfo.InvariantCulture);
                if ((int)r["width"] > 100 && (int)r["height"] > 100 && vis > 0.0) return w;
            }
            for (int i = 0; i < candidates.Count; i++)
            {
                Dictionary<string, object> w = candidates[i];
                Dictionary<string, object> r = (Dictionary<string, object>)w["rect"];
                if ((int)r["width"] > 100 && (int)r["height"] > 100) return w;
            }
            return null;
        }

        // --- COM Explorer & Office ROT on STA Thread with Timeout ---
        private static object ComGetProp(object obj, string propName)
        {
            if (obj == null) return null;
            return obj.GetType().InvokeMember(propName, BindingFlags.GetProperty, null, obj, null);
        }

        private static object ComInvoke(object obj, string methodName, object[] args)
        {
            if (obj == null) return null;
            return obj.GetType().InvokeMember(methodName, BindingFlags.InvokeMethod | BindingFlags.GetProperty, null, obj, args);
        }

        private static void SafeReleaseComObj(object obj)
        {
            if (obj != null && Marshal.IsComObject(obj))
            {
                try
                {
                    Marshal.ReleaseComObject(obj);
                }
                catch
                {
                }
            }
        }

        private static void QueryExplorerAndOfficeComSta(
            int timeoutMs,
            List<Dictionary<string, object>> outExplorer,
            List<Dictionary<string, object>> outOfficeDocs,
            List<Dictionary<string, object>> errors,
            List<Dictionary<string, object>> diagnostics)
        {
            List<Dictionary<string, object>> localExplorer = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> localOffice = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> localErrors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> localDiags = new List<Dictionary<string, object>>();
            ManualResetEventSlim done = new ManualResetEventSlim(false);

            Thread staThread = new Thread(delegate()
            {
                try
                {
                    using (InteractiveDesktopScope desk = new InteractiveDesktopScope(localErrors, localDiags, false))
                    {
                        QueryExplorerComInternal(localExplorer, localErrors);
                        QueryOfficeRotInternal("Word", "Word.Application", "Documents", localOffice, localErrors);
                        QueryOfficeRotInternal("Excel", "Excel.Application", "Workbooks", localOffice, localErrors);
                        QueryOfficeRotInternal("PowerPoint", "PowerPoint.Application", "Presentations", localOffice, localErrors);
                    }
                }
                catch (Exception ex)
                {
                    Dictionary<string, object> e = new Dictionary<string, object>();
                    e["source"] = "Explorer_Office_COM_STA";
                    e["message"] = ex.Message;
                    localErrors.Add(e);
                }
                finally
                {
                    try { done.Set(); } catch { }
                }
            });

            staThread.SetApartmentState(ApartmentState.STA);
            staThread.IsBackground = true;
            staThread.Start();

            if (done.Wait(timeoutMs))
            {
                outExplorer.AddRange(localExplorer);
                outOfficeDocs.AddRange(localOffice);
                errors.AddRange(localErrors);
                diagnostics.AddRange(localDiags);
            }
            else
            {
                Dictionary<string, object> diag = new Dictionary<string, object>();
                diag["source"] = "Explorer_Office_COM_STA";
                diag["message"] = string.Format(CultureInfo.InvariantCulture, "COM Explorer/Office ROT query timed out after {0}ms (non-fatal)", timeoutMs);
                diagnostics.Add(diag);
            }
        }

        private static void QueryExplorerComInternal(
            List<Dictionary<string, object>> outExplorer,
            List<Dictionary<string, object>> localErrors)
        {
            object shell = null;
            object windowsCol = null;
            try
            {
                Type shellType = Type.GetTypeFromProgID("Shell.Application");
                if (shellType == null) return;
                shell = Activator.CreateInstance(shellType);
                windowsCol = ComInvoke(shell, "Windows", null);
                IEnumerable enumerable = windowsCol as IEnumerable;
                if (enumerable == null) return;

                foreach (object w in enumerable)
                {
                    if (w == null) continue;
                    try
                    {
                        long hwndVal = 0;
                        try
                        {
                            object hObj = ComGetProp(w, "HWND");
                            if (hObj != null) hwndVal = Convert.ToInt64(hObj, CultureInfo.InvariantCulture);
                        }
                        catch
                        {
                        }

                        string wName = "";
                        string fullName = "";
                        string locName = "";
                        string locUrl = "";
                        try { object o = ComGetProp(w, "Name"); if (o != null) wName = o.ToString(); } catch { }
                        try { object o = ComGetProp(w, "FullName"); if (o != null) fullName = o.ToString(); } catch { }
                        try { object o = ComGetProp(w, "LocationName"); if (o != null) locName = o.ToString(); } catch { }
                        try { object o = ComGetProp(w, "LocationURL"); if (o != null) locUrl = o.ToString(); } catch { }

                        string folderPath = "";
                        string folderTitle = "";
                        List<string> selectedItems = new List<string>();

                        object doc = null;
                        try
                        {
                            doc = ComGetProp(w, "Document");
                            if (doc != null)
                            {
                                object folder = null;
                                try
                                {
                                    folder = ComGetProp(doc, "Folder");
                                    if (folder != null)
                                    {
                                        try { object tObj = ComGetProp(folder, "Title"); if (tObj != null) folderTitle = tObj.ToString(); } catch { }
                                        object self = null;
                                        try
                                        {
                                            self = ComGetProp(folder, "Self");
                                            if (self != null)
                                            {
                                                object pObj = ComGetProp(self, "Path");
                                                if (pObj != null) folderPath = pObj.ToString();
                                            }
                                        }
                                        catch { }
                                        finally { SafeReleaseComObj(self); }
                                    }
                                }
                                catch { }
                                finally { SafeReleaseComObj(folder); }

                                object selCol = null;
                                try
                                {
                                    selCol = ComInvoke(doc, "SelectedItems", null);
                                    IEnumerable selEnum = selCol as IEnumerable;
                                    if (selEnum != null)
                                    {
                                        foreach (object item in selEnum)
                                        {
                                            if (item == null) continue;
                                            try
                                            {
                                                string itemPath = "";
                                                try { object po = ComGetProp(item, "Path"); if (po != null) itemPath = po.ToString(); } catch { }
                                                if (string.IsNullOrEmpty(itemPath))
                                                {
                                                    try { object no = ComGetProp(item, "Name"); if (no != null) itemPath = no.ToString(); } catch { }
                                                }
                                                if (!string.IsNullOrEmpty(itemPath))
                                                {
                                                    selectedItems.Add(itemPath);
                                                }
                                            }
                                            finally
                                            {
                                                SafeReleaseComObj(item);
                                            }
                                        }
                                    }
                                }
                                catch { }
                                finally { SafeReleaseComObj(selCol); }
                            }
                        }
                        catch { }
                        finally { SafeReleaseComObj(doc); }

                        bool isExplorer =
                            Regex.IsMatch(fullName, @"explorer\.exe$", RegexOptions.IgnoreCase) ||
                            Regex.IsMatch(wName, @"File\s*Explorer|Windows\s*Explorer|Explorer|Esplora\s*file|Esplora\s*risorse", RegexOptions.IgnoreCase) ||
                            !string.IsNullOrEmpty(folderPath);

                        if (isExplorer)
                        {
                            Dictionary<string, object> expEntry = new Dictionary<string, object>();
                            expEntry["hwnd_int"] = hwndVal;
                            expEntry["name"] = wName;
                            expEntry["full_name"] = fullName;
                            expEntry["folder_path"] = folderPath;
                            expEntry["folder_name"] = !string.IsNullOrEmpty(folderTitle) ? folderTitle : locName;
                            expEntry["location_name"] = locName;
                            expEntry["location_url"] = locUrl;
                            expEntry["selected_items"] = selectedItems;
                            expEntry["is_virtual"] = string.IsNullOrEmpty(folderPath);
                            outExplorer.Add(expEntry);
                        }
                    }
                    catch (Exception itemEx)
                    {
                        Dictionary<string, object> e = new Dictionary<string, object>();
                        e["source"] = "Explorer_COM_Item";
                        e["message"] = itemEx.Message;
                        localErrors.Add(e);
                    }
                    finally
                    {
                        SafeReleaseComObj(w);
                    }
                }
            }
            catch (Exception ex)
            {
                Dictionary<string, object> e = new Dictionary<string, object>();
                e["source"] = "Explorer_COM";
                e["message"] = ex.Message;
                localErrors.Add(e);
            }
            finally
            {
                SafeReleaseComObj(windowsCol);
                SafeReleaseComObj(shell);
            }
        }

        private static void QueryOfficeRotInternal(
            string appLabel,
            string progId,
            string docsProp,
            List<Dictionary<string, object>> outOfficeDocs,
            List<Dictionary<string, object>> localErrors)
        {
            object app = null;
            object docs = null;
            try
            {
                try
                {
                    app = Marshal.GetActiveObject(progId);
                }
                catch (COMException cex)
                {
                    // MK_E_UNAVAILABLE (-2147221021) or CO_E_CLASSSTRING (-2147221005) -> app not running
                    if (cex.ErrorCode != -2147221021 && cex.ErrorCode != -2147221005)
                    {
                        Dictionary<string, object> e = new Dictionary<string, object>();
                        e["source"] = "Office_ROT_" + appLabel;
                        e["message"] = cex.Message;
                        localErrors.Add(e);
                    }
                    return;
                }

                if (app == null) return;
                docs = ComGetProp(app, docsProp);
                if (docs == null) return;

                int count = 0;
                try
                {
                    object cObj = ComGetProp(docs, "Count");
                    if (cObj != null) count = Convert.ToInt32(cObj, CultureInfo.InvariantCulture);
                }
                catch
                {
                }

                for (int i = 1; i <= count; i++)
                {
                    object d = null;
                    try
                    {
                        d = ComInvoke(docs, "Item", new object[] { i });
                        if (d == null) continue;
                        string dName = "";
                        string dFull = "";
                        string dPath = "";
                        try { object o = ComGetProp(d, "Name"); if (o != null) dName = o.ToString(); } catch { }
                        try { object o = ComGetProp(d, "FullName"); if (o != null) dFull = o.ToString(); } catch { }
                        try { object o = ComGetProp(d, "Path"); if (o != null) dPath = o.ToString(); } catch { }

                        if (!string.IsNullOrEmpty(dName) || !string.IsNullOrEmpty(dFull))
                        {
                            Dictionary<string, object> docInfo = new Dictionary<string, object>();
                            docInfo["app"] = appLabel;
                            if (!string.IsNullOrEmpty(progId)) docInfo["prog_id"] = progId;
                            if (!string.IsNullOrEmpty(dName)) docInfo["name"] = dName;
                            if (!string.IsNullOrEmpty(dFull)) docInfo["full_name"] = dFull;
                            if (!string.IsNullOrEmpty(dPath)) docInfo["path"] = dPath;
                            outOfficeDocs.Add(docInfo);
                        }
                    }
                    catch (Exception itemEx)
                    {
                        Dictionary<string, object> e = new Dictionary<string, object>();
                        e["source"] = "Office_ROT_" + appLabel + "_Item";
                        e["message"] = itemEx.Message;
                        localErrors.Add(e);
                    }
                    finally
                    {
                        SafeReleaseComObj(d);
                    }
                }
            }
            catch (Exception ex)
            {
                Dictionary<string, object> e = new Dictionary<string, object>();
                e["source"] = "Office_ROT_" + appLabel;
                e["message"] = ex.Message;
                localErrors.Add(e);
            }
            finally
            {
                SafeReleaseComObj(docs);
                SafeReleaseComObj(app);
            }
        }

        private static List<Dictionary<string, object>> AggregateExplorerWindows(
            List<Dictionary<string, object>> rawExplorer,
            List<Dictionary<string, object>> zWindows)
        {
            Dictionary<long, Dictionary<string, object>> zByHwnd = new Dictionary<long, Dictionary<string, object>>();
            for (int i = 0; i < zWindows.Count; i++)
            {
                long hInt = (long)zWindows[i]["hwnd_int"];
                if (!zByHwnd.ContainsKey(hInt))
                {
                    zByHwnd[hInt] = zWindows[i];
                }
            }

            Dictionary<long, List<Dictionary<string, object>>> grouped = new Dictionary<long, List<Dictionary<string, object>>>();
            List<long> groupOrder = new List<long>();
            List<Dictionary<string, object>> anonymous = new List<Dictionary<string, object>>();

            for (int i = 0; i < rawExplorer.Count; i++)
            {
                Dictionary<string, object> entry = rawExplorer[i];
                long hwndVal = (long)entry["hwnd_int"];
                Dictionary<string, object> tabObj = new Dictionary<string, object>();
                tabObj["folder_path"] = entry["folder_path"];
                tabObj["folder_name"] = entry["folder_name"];
                tabObj["location_url"] = entry["location_url"];
                tabObj["selected_items"] = entry["selected_items"];
                tabObj["is_virtual"] = entry["is_virtual"];
                tabObj["name"] = entry["name"];
                tabObj["is_active"] = false;

                if (hwndVal > 0)
                {
                    if (!grouped.ContainsKey(hwndVal))
                    {
                        grouped[hwndVal] = new List<Dictionary<string, object>>();
                        groupOrder.Add(hwndVal);
                    }
                    grouped[hwndVal].Add(tabObj);
                }
                else
                {
                    anonymous.Add(tabObj);
                }
            }

            List<Dictionary<string, object>> aggregated = new List<Dictionary<string, object>>();
            for (int gi = 0; gi < groupOrder.Count; gi++)
            {
                long hwndVal = groupOrder[gi];
                List<Dictionary<string, object>> tabs = grouped[hwndVal];
                Dictionary<string, object> zw = null;
                zByHwnd.TryGetValue(hwndVal, out zw);
                string winTitle = zw != null ? zw["title"].ToString() : "";

                int activeIdx = 0;
                bool matchedByTitle = false;
                if (!string.IsNullOrEmpty(winTitle))
                {
                    string wtLow = winTitle.ToLowerInvariant();
                    for (int idx = 0; idx < tabs.Count; idx++)
                    {
                        string fname = (tabs[idx]["folder_name"] ?? "").ToString().ToLowerInvariant();
                        string fpath = (tabs[idx]["folder_path"] ?? "").ToString().ToLowerInvariant();
                        string baseDir = !string.IsNullOrEmpty(fpath) ? Path.GetFileName(fpath.TrimEnd('\\', '/')) : "";
                        if ((!string.IsNullOrEmpty(fname) && (wtLow == fname || wtLow.StartsWith(fname + " ", StringComparison.Ordinal))) ||
                            (!string.IsNullOrEmpty(baseDir) && (wtLow == baseDir || wtLow.StartsWith(baseDir + " ", StringComparison.Ordinal))))
                        {
                            activeIdx = idx;
                            matchedByTitle = true;
                            break;
                        }
                    }
                    if (!matchedByTitle)
                    {
                        for (int idx = 0; idx < tabs.Count; idx++)
                        {
                            List<string> sel = tabs[idx]["selected_items"] as List<string>;
                            if (sel != null && sel.Count > 0)
                            {
                                activeIdx = idx;
                                break;
                            }
                        }
                    }
                }

                for (int idx = 0; idx < tabs.Count; idx++)
                {
                    tabs[idx]["tab_index"] = idx;
                    if (idx == activeIdx) tabs[idx]["is_active"] = true;
                    else tabs[idx].Remove("is_active");
                    if (string.IsNullOrEmpty((tabs[idx]["folder_path"] ?? "").ToString())) tabs[idx].Remove("folder_path");
                    if (string.IsNullOrEmpty((tabs[idx]["folder_name"] ?? "").ToString())) tabs[idx].Remove("folder_name");
                    if (string.IsNullOrEmpty((tabs[idx]["location_url"] ?? "").ToString())) tabs[idx].Remove("location_url");
                    if (string.IsNullOrEmpty((tabs[idx]["name"] ?? "").ToString())) tabs[idx].Remove("name");
                    List<string> sel = tabs[idx].ContainsKey("selected_items") ? tabs[idx]["selected_items"] as List<string> : null;
                    if (sel == null || sel.Count == 0) tabs[idx].Remove("selected_items");
                    if (tabs[idx].ContainsKey("is_virtual") && tabs[idx]["is_virtual"] is bool && !(bool)tabs[idx]["is_virtual"])
                    {
                        tabs[idx].Remove("is_virtual");
                    }
                }

                Dictionary<string, object> activeTab = tabs[activeIdx];
                Dictionary<string, object> obj = new Dictionary<string, object>();
                obj["hwnd"] = FormatHwnd(new IntPtr(hwndVal));
                if (!string.IsNullOrEmpty(winTitle)) obj["window_title"] = winTitle;
                if (activeTab.ContainsKey("name")) obj["name"] = activeTab["name"];
                if (activeTab.ContainsKey("folder_path")) obj["folder_path"] = activeTab["folder_path"];
                if (activeTab.ContainsKey("folder_name")) obj["folder_name"] = activeTab["folder_name"];
                if (activeTab.ContainsKey("location_url")) obj["location_url"] = activeTab["location_url"];
                if (activeTab.ContainsKey("selected_items")) obj["selected_items"] = activeTab["selected_items"];
                if (activeTab.ContainsKey("is_virtual")) obj["is_virtual"] = true;
                if (tabs.Count > 1)
                {
                    obj["tabs_count"] = tabs.Count;
                    obj["tabs"] = tabs;
                }
                if (zw != null)
                {
                    obj["z_index"] = zw["z_index"];
                    if (!string.Equals(zw["state"].ToString(), "normal", StringComparison.Ordinal))
                    {
                        obj["state"] = zw["state"];
                    }
                    obj["monitor_index"] = zw["monitor_index"];
                    obj["visible_pct"] = zw["visible_pct"];
                }
                aggregated.Add(obj);
            }

            for (int i = 0; i < anonymous.Count; i++)
            {
                Dictionary<string, object> t = anonymous[i];
                if (string.IsNullOrEmpty((t["folder_path"] ?? "").ToString())) t.Remove("folder_path");
                if (string.IsNullOrEmpty((t["folder_name"] ?? "").ToString())) t.Remove("folder_name");
                if (string.IsNullOrEmpty((t["location_url"] ?? "").ToString())) t.Remove("location_url");
                if (string.IsNullOrEmpty((t["name"] ?? "").ToString())) t.Remove("name");
                List<string> sel = t.ContainsKey("selected_items") ? t["selected_items"] as List<string> : null;
                if (sel == null || sel.Count == 0) t.Remove("selected_items");
                if (t.ContainsKey("is_virtual") && t["is_virtual"] is bool && !(bool)t["is_virtual"])
                {
                    t.Remove("is_virtual");
                }

                Dictionary<string, object> obj = new Dictionary<string, object>();
                obj["hwnd"] = "0x0";
                if (t.ContainsKey("name")) obj["name"] = t["name"];
                if (t.ContainsKey("folder_path")) obj["folder_path"] = t["folder_path"];
                if (t.ContainsKey("folder_name")) obj["folder_name"] = t["folder_name"];
                if (t.ContainsKey("location_url")) obj["location_url"] = t["location_url"];
                if (t.ContainsKey("selected_items")) obj["selected_items"] = t["selected_items"];
                if (t.ContainsKey("is_virtual")) obj["is_virtual"] = true;
                aggregated.Add(obj);
            }

            return aggregated;
        }

        // --- Native UIA Browser Inspector (AutoSetFocus = 0, ControlViewWalker, Stop before Document) ---
        private sealed class BrowserNodeDepth
        {
            public IntPtr Element;
            public int Depth;
            public BrowserNodeDepth(IntPtr el, int d)
            {
                Element = el;
                Depth = d;
            }
        }

        private static int ScoreOmnibox(string name, string autoId, string className)
        {
            string n = (name ?? "").ToLowerInvariant();
            string a = (autoId ?? "").ToLowerInvariant();
            string c = (className ?? "").ToLowerInvariant();
            if (a.IndexOf("omnibox", StringComparison.Ordinal) >= 0 ||
                a.IndexOf("urlbar", StringComparison.Ordinal) >= 0 ||
                a == "address" ||
                a.IndexOf("addressbar", StringComparison.Ordinal) >= 0 ||
                c.IndexOf("omniboxviewviews", StringComparison.Ordinal) >= 0)
            {
                return 3;
            }
            if (n.IndexOf("barra degli indirizzi e di ricerca", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("address and search bar", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("search or enter address", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("barra degli indirizzi", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("address bar", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("indirizzo", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("address", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("url", StringComparison.Ordinal) >= 0)
            {
                return 2;
            }
            if (n.IndexOf("search", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("ricerca", StringComparison.Ordinal) >= 0 ||
                n.IndexOf("cerca", StringComparison.Ordinal) >= 0)
            {
                return 1;
            }
            return 0;
        }

        private static bool LooksLikeUrlOrPath(string val)
        {
            if (string.IsNullOrEmpty(val)) return false;
            string v = val.ToLowerInvariant();
            return v.IndexOf("http://", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("https://", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("file://", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("chrome://", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("edge://", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("brave://", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("about:", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("localhost", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf(".", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("\\", StringComparison.Ordinal) >= 0 ||
                   v.IndexOf("/", StringComparison.Ordinal) >= 0;
        }

        private Dictionary<string, object> InspectBrowserWindowUia(
            IntPtr hwnd,
            bool wantUrl,
            bool wantTabs,
            List<Dictionary<string, object>> errors)
        {
            Stopwatch sw = Stopwatch.StartNew();
            EnsureZeroFocusMode();

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["hwnd"] = FormatHwnd(hwnd);
            res["url"] = null;
            res["edit_name"] = "";
            res["edit_automation_id"] = "";
            res["status"] = "not_found";
            List<Dictionary<string, object>> tabs = new List<Dictionary<string, object>>();
            res["tabs"] = tabs;

            IntPtr rootEl = UiaCom.ElementFromHandle(_uia2, hwnd);
            if (rootEl == IntPtr.Zero)
            {
                sw.Stop();
                res["status"] = "root_null";
                res["duration_ms"] = sw.ElapsedMilliseconds;
                return res;
            }

            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            if (walker == IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref rootEl);
                sw.Stop();
                res["status"] = "walker_null";
                res["duration_ms"] = sw.ElapsedMilliseconds;
                return res;
            }

            Queue<BrowserNodeDepth> queue = new Queue<BrowserNodeDepth>();
            queue.Enqueue(new BrowserNodeDepth(rootEl, 0));

            int visited = 0;
            const int maxNodes = 2500;
            const int maxDepth = 20;

            int bestScore = 0;
            string bestUrl = null;
            string bestEditName = "";
            string bestAutoId = "";

            try
            {
                while (queue.Count > 0 && visited < maxNodes)
                {
                    BrowserNodeDepth cur = queue.Dequeue();
                    IntPtr node = cur.Element;
                    visited++;

                    try
                    {
                        int ct = UiaCom.GetElementControlType(node);
                        if (ct == UiaCom.UIA_DocumentControlTypeId)
                        {
                            continue;
                        }

                        if (wantTabs && ct == UiaCom.UIA_TabItemControlTypeId)
                        {
                            string tabName = UiaCom.GetElementName(node);
                            bool isSel = UiaCom.SelectionItemGetIsSelected(node);
                            if (!string.IsNullOrEmpty(tabName))
                            {
                                Dictionary<string, object> ti = new Dictionary<string, object>();
                                ti["name"] = tabName;
                                if (isSel) ti["is_selected"] = true;
                                tabs.Add(ti);
                            }
                            continue;
                        }

                        if (wantUrl && ct == UiaCom.UIA_EditControlTypeId)
                        {
                            string eName = UiaCom.GetElementName(node);
                            string eAuto = UiaCom.GetElementAutomationId(node);
                            string eClass = UiaCom.GetElementClassName(node);
                            int score = ScoreOmnibox(eName, eAuto, eClass);
                            if (score > 0)
                            {
                                string val = UiaCom.ValueGetCurrentValue(node);
                                if (!string.IsNullOrEmpty(val) && (score >= 2 || LooksLikeUrlOrPath(val)))
                                {
                                    if (score > bestScore)
                                    {
                                        bestScore = score;
                                        bestUrl = val;
                                        bestEditName = eName;
                                        bestAutoId = eAuto;
                                    }
                                }
                            }
                        }

                        if (cur.Depth < maxDepth)
                        {
                            IntPtr child = UiaCom.WalkerGetFirstChild(walker, node);
                            while (child != IntPtr.Zero)
                            {
                                IntPtr nextSib = UiaCom.WalkerGetNextSibling(walker, child);
                                queue.Enqueue(new BrowserNodeDepth(child, cur.Depth + 1));
                                child = nextSib;
                            }
                        }
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref node);
                    }
                }

                if (wantUrl && !string.IsNullOrEmpty(bestUrl))
                {
                    res["url"] = bestUrl;
                    res["edit_name"] = bestEditName;
                    res["edit_automation_id"] = bestAutoId;
                    res["status"] = "success";
                }
                else if (wantTabs && tabs.Count > 0 && !wantUrl)
                {
                    res["status"] = "tabs_only_success";
                }
                else if (wantTabs && tabs.Count > 0)
                {
                    res["status"] = "tabs_found_url_not_found";
                }
                else
                {
                    res["status"] = "not_found";
                }
            }
            catch (Exception ex)
            {
                res["status"] = "error: " + ex.Message;
                if (errors != null)
                {
                    Dictionary<string, object> e = new Dictionary<string, object>();
                    e["source"] = "UIA_InspectWindow";
                    e["hwnd"] = FormatHwnd(hwnd);
                    e["message"] = ex.Message;
                    errors.Add(e);
                }
            }
            finally
            {
                while (queue.Count > 0)
                {
                    BrowserNodeDepth rem = queue.Dequeue();
                    IntPtr remEl = rem.Element;
                    UiaCom.SafeRelease(ref remEl);
                }
                UiaCom.SafeRelease(ref walker);
            }

            sw.Stop();
            res["duration_ms"] = sw.ElapsedMilliseconds;
            return res;
        }

        private static string StripBrowserSuffix(string title)
        {
            if (string.IsNullOrEmpty(title)) return "";
            string cleaned = Regex.Replace(
                title,
                @"\s*[-\u2013\u2014]\s*(?:Profilo\s+\d+\s*[-\u2013\u2014]\s*|Personal\s*[-\u2013\u2014]\s*|Work\s*[-\u2013\u2014]\s*)?(?:Google Chrome|Brave|Microsoft\s*Edge|Mozilla Firefox|Opera|Vivaldi)(?:\s*\(.*?\))?$",
                "",
                RegexOptions.IgnoreCase).Trim();
            return !string.IsNullOrEmpty(cleaned) ? cleaned : title.Trim();
        }

        private static string ExtractFilenameFromUrl(string urlStr)
        {
            if (string.IsNullOrEmpty(urlStr)) return null;
            try
            {
                Uri uri;
                if (Uri.TryCreate(urlStr, UriKind.Absolute, out uri))
                {
                    string path = Uri.UnescapeDataString(uri.AbsolutePath ?? "");
                    string trimmed = path.TrimEnd('/', '\\');
                    string b = Path.GetFileName(trimmed);
                    return !string.IsNullOrEmpty(b) ? b : null;
                }
                int qIdx = urlStr.IndexOfAny(new char[] { '?', '#' });
                string clean = qIdx >= 0 ? urlStr.Substring(0, qIdx) : urlStr;
                string b2 = Path.GetFileName(clean.TrimEnd('/', '\\'));
                return !string.IsNullOrEmpty(b2) ? b2 : null;
            }
            catch
            {
                return null;
            }
        }

        private static Dictionary<string, object> InferBrowserOrViewerContext(
            Dictionary<string, object> windowInfo,
            bool withUrl,
            bool withTabs,
            Dictionary<string, object> uiaRes)
        {
            string cat = windowInfo["category"].ToString();
            string title = windowInfo["title"].ToString();

            string inferredService = null;
            string inferredDocument = null;
            string realUrl = null;
            List<Dictionary<string, object>> tabs = new List<Dictionary<string, object>>();
            bool uiaAttempted = false;
            string uiaStatus = "fastpath_title_only";
            double uiaDurationMs = 0.0;

            if (cat == "browser")
            {
                if ((withUrl || withTabs) && uiaRes != null)
                {
                    uiaAttempted = true;
                    realUrl = uiaRes["url"] != null ? uiaRes["url"].ToString() : null;
                    if (uiaRes["tabs"] is List<Dictionary<string, object>>)
                    {
                        tabs = (List<Dictionary<string, object>>)uiaRes["tabs"];
                    }
                    uiaStatus = uiaRes["status"] != null ? uiaRes["status"].ToString() : "unknown";
                    uiaDurationMs = Convert.ToDouble(uiaRes["duration_ms"], CultureInfo.InvariantCulture);
                }

                string cleanTitle = StripBrowserSuffix(title);
                string titleLower = cleanTitle.ToLowerInvariant();
                string urlLower = (realUrl ?? "").ToLowerInvariant();
                string combined = (titleLower + " " + urlLower).Trim();

                bool isPdf = Regex.IsMatch(titleLower, @"\.pdf(?:\b|$|[?#])") || Regex.IsMatch(urlLower, @"\.pdf(?:\b|$|[?#])");
                string matchedDocExt = null;
                for (int i = 0; i < DocExtensions.Length; i++)
                {
                    string ext = DocExtensions[i];
                    if (titleLower.IndexOf(ext, StringComparison.Ordinal) >= 0 || urlLower.IndexOf(ext, StringComparison.Ordinal) >= 0)
                    {
                        matchedDocExt = ext;
                        break;
                    }
                }
                bool isFileScheme = urlLower.IndexOf("file:///", StringComparison.Ordinal) >= 0 ||
                                    titleLower.IndexOf("file:///", StringComparison.Ordinal) >= 0;

                if (isPdf)
                {
                    inferredService = "PDF in Browser";
                    if (titleLower.IndexOf(".pdf", StringComparison.Ordinal) >= 0)
                    {
                        inferredDocument = cleanTitle;
                    }
                    else
                    {
                        string fromUrl = ExtractFilenameFromUrl(realUrl);
                        inferredDocument = !string.IsNullOrEmpty(fromUrl) ? fromUrl : cleanTitle;
                    }
                }
                else if (matchedDocExt != null || isFileScheme)
                {
                    inferredService = "File Locale in Browser";
                    if (matchedDocExt != null && titleLower.IndexOf(matchedDocExt, StringComparison.Ordinal) >= 0)
                    {
                        inferredDocument = cleanTitle;
                    }
                    else
                    {
                        string fromUrl = ExtractFilenameFromUrl(realUrl);
                        inferredDocument = !string.IsNullOrEmpty(fromUrl) ? fromUrl : cleanTitle;
                    }
                }
                else if (combined.IndexOf("google calendar", StringComparison.Ordinal) >= 0 ||
                         urlLower.IndexOf("calendar.google.com", StringComparison.Ordinal) >= 0 ||
                         titleLower.IndexOf("calendario", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "Google Calendar";
                }
                else if (titleLower.IndexOf("fogli google", StringComparison.Ordinal) >= 0 ||
                         titleLower.IndexOf("google sheets", StringComparison.Ordinal) >= 0 ||
                         urlLower.IndexOf("docs.google.com/spreadsheets", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "Google Sheets";
                }
                else if (titleLower.IndexOf("documenti google", StringComparison.Ordinal) >= 0 ||
                         titleLower.IndexOf("google docs", StringComparison.Ordinal) >= 0 ||
                         urlLower.IndexOf("docs.google.com/document", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "Google Docs";
                }
                else if (combined.IndexOf("gmail", StringComparison.Ordinal) >= 0 ||
                         urlLower.IndexOf("mail.google.com", StringComparison.Ordinal) >= 0 ||
                         titleLower.IndexOf("posta in arrivo", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "Gmail";
                }
                else if (combined.IndexOf("github", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "GitHub";
                }
                else if (combined.IndexOf("youtube", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "YouTube";
                }
                else if (combined.IndexOf("chatgpt", StringComparison.Ordinal) >= 0 ||
                         urlLower.IndexOf("openai.com", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "ChatGPT";
                }
                else if (titleLower.IndexOf("back-office", StringComparison.Ordinal) >= 0 ||
                         combined.IndexOf("127.0.0.1:3016", StringComparison.Ordinal) >= 0 ||
                         combined.IndexOf("localhost:3016", StringComparison.Ordinal) >= 0)
                {
                    inferredService = "Unified Back-Office Suite (:3016)";
                }
            }
            else if (cat == "pdf_viewer" || cat == "editor" || cat == "office" || cat == "file_dialog")
            {
                inferredDocument = title;
            }

            Dictionary<string, object> ctx = new Dictionary<string, object>();
            ctx["hwnd"] = windowInfo["hwnd"];
            ctx["process_name"] = windowInfo["process_name"];
            ctx["category"] = cat;
            if (!string.IsNullOrEmpty(title)) ctx["window_title"] = title;
            ctx["monitor_index"] = windowInfo["monitor_index"];
            ctx["visible_pct"] = windowInfo["visible_pct"];
            if (!string.IsNullOrEmpty(inferredService)) ctx["inferred_service"] = inferredService;
            if (!string.IsNullOrEmpty(inferredDocument)) ctx["inferred_document"] = inferredDocument;
            if (!string.IsNullOrEmpty(realUrl)) ctx["real_url"] = realUrl;
            if (tabs.Count > 0)
            {
                ctx["tabs_count"] = tabs.Count;
                ctx["tabs"] = tabs;
            }
            if (uiaAttempted)
            {
                ctx["uia_attempted"] = true;
                if (!string.IsNullOrEmpty(uiaStatus)) ctx["uia_status"] = uiaStatus;
                if (uiaDurationMs > 0) ctx["uia_duration_ms"] = uiaDurationMs;
            }
            else if (!string.IsNullOrEmpty(uiaStatus) && uiaStatus != "not_applicable")
            {
                ctx["uia_status"] = uiaStatus;
            }
            return ctx;
        }

        // --- Title Candidate Extraction & Immediate Resolution ---
        private static string ExtractCandidateFromTitle(string title, string category)
        {
            if (string.IsNullOrEmpty(title)) return null;

            Match absMatch = Regex.Match(title, @"([A-Za-z]:\\[^<>""|?*\r\n]+|\\\\[^<>""|?*\r\n]+)");
            if (absMatch.Success)
            {
                string rawPath = absMatch.Groups[1].Value.Trim();
                for (int i = 0; i < AppTitleSuffixes.Length; i++)
                {
                    string pat = @"\s*[-\u2013\u2014]\s*" + Regex.Escape(AppTitleSuffixes[i]) + @".*$";
                    rawPath = Regex.Replace(rawPath, pat, "", RegexOptions.IgnoreCase).Trim();
                }
                rawPath = rawPath.Trim(' ', '*', '\u25CF', '\u2022');
                if (!string.IsNullOrEmpty(rawPath))
                {
                    return rawPath;
                }
            }

            string cleaned = title.Trim();
            for (int pass = 0; pass < 2; pass++)
            {
                for (int i = 0; i < AppTitleSuffixes.Length; i++)
                {
                    string pat = @"\s*[-\u2013\u2014]\s*(?:\[[^\]]+\]\s*)?" + Regex.Escape(AppTitleSuffixes[i]) + @"(?:\s*[-\u2013\u2014].*)?$";
                    cleaned = Regex.Replace(cleaned, pat, "", RegexOptions.IgnoreCase).Trim();
                }
            }

            cleaned = Regex.Replace(
                cleaned,
                @"\s*[\[(](?:Modalit[àa]\s+protetta|Protected\s+View|Sola\s+lettura|Read-Only|Compatibilit[àa]|Compatibility\s+Mode)[\])]\s*$",
                "",
                RegexOptions.IgnoreCase).Trim();

            cleaned = cleaned.TrimStart('*', '\u25CF', '\u2022', ' ').TrimEnd('*', ' ').Trim();

            if (cleaned.IndexOf(" - ", StringComparison.Ordinal) >= 0 ||
                cleaned.IndexOf(" \u2014 ", StringComparison.Ordinal) >= 0 ||
                cleaned.IndexOf(" \u2013 ", StringComparison.Ordinal) >= 0)
            {
                string[] rawParts = Regex.Split(cleaned, @"\s*[-\u2013\u2014]\s*");
                List<string> parts = new List<string>();
                for (int i = 0; i < rawParts.Length; i++)
                {
                    string pt = rawParts[i].Trim().Trim('*');
                    if (!string.IsNullOrEmpty(pt)) parts.Add(pt);
                }
                if (parts.Count > 0)
                {
                    string extPart = null;
                    for (int i = 0; i < parts.Count; i++)
                    {
                        string pl = parts[i].ToLowerInvariant();
                        for (int j = 0; j < DocExtensions.Length; j++)
                        {
                            if (pl.EndsWith(DocExtensions[j], StringComparison.Ordinal))
                            {
                                extPart = parts[i];
                                break;
                            }
                        }
                        if (extPart != null) break;
                    }
                    cleaned = extPart != null ? extPart : parts[0];
                }
            }

            string low = cleaned.ToLowerInvariant();
            if (GenericUntitledNames.Contains(low)) return null;

            bool hasKnownExt = false;
            for (int i = 0; i < DocExtensions.Length; i++)
            {
                if (low.EndsWith(DocExtensions[i], StringComparison.Ordinal))
                {
                    hasKnownExt = true;
                    break;
                }
            }
            if (!hasKnownExt)
            {
                hasKnownExt = Regex.IsMatch(low, @"\.[a-z0-9]{2,5}$");
            }

            if (!hasKnownExt && category != "office" && category != "pdf_viewer" && category != "editor")
            {
                return null;
            }
            if (!hasKnownExt && category == "other")
            {
                return null;
            }

            return cleaned.Length >= 2 ? cleaned : null;
        }

        private static bool MatchCandidateName(string candidate, string filePath)
        {
            if (string.IsNullOrEmpty(filePath) || string.IsNullOrEmpty(candidate)) return false;
            string baseName = Path.GetFileName(filePath);
            if (string.Equals(baseName, candidate, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            string candExt = Path.GetExtension(candidate);
            if (string.IsNullOrEmpty(candExt))
            {
                string candStem = Path.GetFileNameWithoutExtension(candidate);
                string baseStem = Path.GetFileNameWithoutExtension(baseName);
                return string.Equals(candStem, baseStem, StringComparison.OrdinalIgnoreCase);
            }
            return false;
        }

        private static string SearchExplorerSelected(string candidate, List<Dictionary<string, object>> explorerWindows)
        {
            for (int i = 0; i < explorerWindows.Count; i++)
            {
                Dictionary<string, object> exp = explorerWindows[i];
                List<string> pools = new List<string>();
                List<string> topSel = exp.ContainsKey("selected_items") ? exp["selected_items"] as List<string> : null;
                if (topSel != null) pools.AddRange(topSel);
                List<Dictionary<string, object>> tabs = exp.ContainsKey("tabs") ? exp["tabs"] as List<Dictionary<string, object>> : null;
                if (tabs != null)
                {
                    for (int t = 0; t < tabs.Count; t++)
                    {
                        Dictionary<string, object> tab = tabs[t];
                        List<string> tabSel = tab.ContainsKey("selected_items") ? tab["selected_items"] as List<string> : null;
                        if (tabSel != null) pools.AddRange(tabSel);
                    }
                }
                for (int p = 0; p < pools.Count; p++)
                {
                    string item = pools[p];
                    if (!string.IsNullOrEmpty(item) && MatchCandidateName(candidate, item) && File.Exists(item))
                    {
                        return item;
                    }
                }
            }
            return null;
        }

        private static string SearchExplorerFolders(string candidate, List<Dictionary<string, object>> explorerWindows)
        {
            List<string> folders = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int i = 0; i < explorerWindows.Count; i++)
            {
                Dictionary<string, object> exp = explorerWindows[i];
                List<string> dirCandidates = new List<string>();
                if (exp.ContainsKey("folder_path") && exp["folder_path"] != null)
                {
                    dirCandidates.Add(exp["folder_path"].ToString());
                }
                List<Dictionary<string, object>> tabs = exp.ContainsKey("tabs") ? exp["tabs"] as List<Dictionary<string, object>> : null;
                if (tabs != null)
                {
                    for (int t = 0; t < tabs.Count; t++)
                    {
                        Dictionary<string, object> tab = tabs[t];
                        if (tab.ContainsKey("folder_path") && tab["folder_path"] != null)
                        {
                            dirCandidates.Add(tab["folder_path"].ToString());
                        }
                    }
                }
                for (int d = 0; d < dirCandidates.Count; d++)
                {
                    string dir = dirCandidates[d];
                    if (!string.IsNullOrEmpty(dir) && !seen.Contains(dir) && Directory.Exists(dir))
                    {
                        seen.Add(dir);
                        folders.Add(dir);
                    }
                }
            }

            bool hasExt = !string.IsNullOrEmpty(Path.GetExtension(candidate));
            for (int i = 0; i < folders.Count; i++)
            {
                string folder = folders[i];
                try
                {
                    string direct = Path.Combine(folder, candidate);
                    if (File.Exists(direct))
                    {
                        return direct;
                    }
                    if (!hasExt)
                    {
                        string[] files = Directory.GetFiles(folder);
                        for (int f = 0; f < files.Length; f++)
                        {
                            if (MatchCandidateName(candidate, files[f]))
                            {
                                return files[f];
                            }
                        }
                    }
                }
                catch
                {
                }
            }
            return null;
        }

        private static void ResolveImmediateOpenDocumentPaths(
            List<Dictionary<string, object>> zWindows,
            Dictionary<string, object> effectiveTargetWindow,
            List<Dictionary<string, object>> explorerWindows,
            List<Dictionary<string, object>> officeOpenDocs,
            List<Dictionary<string, object>> outCandidateTitles,
            List<Dictionary<string, object>> outResolvedDocuments,
            List<Dictionary<string, object>> outUnresolvedCandidates)
        {
            long targetHwndInt = effectiveTargetWindow != null ? (long)effectiveTargetWindow["hwnd_int"] : -1L;
            List<Dictionary<string, object>> ordered = new List<Dictionary<string, object>>();
            if (effectiveTargetWindow != null) ordered.Add(effectiveTargetWindow);
            ordered.AddRange(zWindows);

            HashSet<long> seenHwnds = new HashSet<long>();
            List<Dictionary<string, object>> candWindows = new List<Dictionary<string, object>>();
            List<string> candNames = new List<string>();

            for (int i = 0; i < ordered.Count; i++)
            {
                Dictionary<string, object> w = ordered[i];
                if (w == null) continue;
                long hInt = (long)w["hwnd_int"];
                if (seenHwnds.Contains(hInt)) continue;
                if ((bool)w["is_antigravity"] || (bool)w["is_cloaked"] || w["state"].ToString() == "minimized") continue;

                string cat = w["category"].ToString();
                bool isTarget = (hInt == targetHwndInt);
                if (cat == "browser") continue;
                if (!isTarget && cat != "office" && cat != "pdf_viewer" && cat != "editor" && cat != "other") continue;

                string candName = ExtractCandidateFromTitle(w["title"].ToString(), cat);
                if (string.IsNullOrEmpty(candName)) continue;

                seenHwnds.Add(hInt);
                candWindows.Add(w);
                candNames.Add(candName);
            }

            if (candWindows.Count == 0) return;

            List<string> officePaths = new List<string>();
            for (int i = 0; i < officeOpenDocs.Count; i++)
            {
                string fn = (officeOpenDocs[i]["full_name"] ?? "").ToString();
                if (!string.IsNullOrEmpty(fn) && File.Exists(fn))
                {
                    officePaths.Add(fn);
                }
            }

            for (int i = 0; i < candWindows.Count; i++)
            {
                Dictionary<string, object> w = candWindows[i];
                string cand = candNames[i];
                string cat = w["category"].ToString();

                string windowTitlePath = null;
                try
                {
                    if (Path.IsPathRooted(cand) && File.Exists(cand))
                    {
                        windowTitlePath = cand;
                    }
                }
                catch
                {
                }

                string resolvedPath = null;
                string source = null;

                // 0. Absolute path already in window title
                if (!string.IsNullOrEmpty(windowTitlePath))
                {
                    resolvedPath = windowTitlePath;
                    source = "window_title_path";
                }

                // 0b. Direct match against Office COM ROT
                if (resolvedPath == null && cat == "office")
                {
                    for (int opIdx = 0; opIdx < officePaths.Count; opIdx++)
                    {
                        if (MatchCandidateName(cand, officePaths[opIdx]))
                        {
                            resolvedPath = officePaths[opIdx];
                            source = "office_com";
                            break;
                        }
                    }
                }

                // 1. Selected files in Explorer
                if (resolvedPath == null)
                {
                    string hit = SearchExplorerSelected(cand, explorerWindows);
                    if (!string.IsNullOrEmpty(hit))
                    {
                        resolvedPath = hit;
                        source = "explorer_selected";
                    }
                }

                // 2. Open folders in Explorer
                if (resolvedPath == null)
                {
                    string hit = SearchExplorerFolders(cand, explorerWindows);
                    if (!string.IsNullOrEmpty(hit))
                    {
                        resolvedPath = hit;
                        source = "explorer_folder";
                    }
                }

                Dictionary<string, object> candInfo = new Dictionary<string, object>();
                candInfo["hwnd"] = w["hwnd"];
                candInfo["process_name"] = w["process_name"];
                if (!string.IsNullOrEmpty(cat)) candInfo["category"] = cat;
                candInfo["window_title"] = w["title"];
                if (!string.IsNullOrEmpty(cand)) candInfo["candidate_name"] = cand;
                if (!string.IsNullOrEmpty(windowTitlePath)) candInfo["window_title_path"] = windowTitlePath;
                candInfo["z_index"] = w["z_index"];
                if (!string.IsNullOrEmpty(resolvedPath)) candInfo["resolved_path"] = resolvedPath;
                if (!string.IsNullOrEmpty(source)) candInfo["resolution_source"] = source;
                outCandidateTitles.Add(candInfo);

                if (!string.IsNullOrEmpty(resolvedPath))
                {
                    Dictionary<string, object> docEntry = new Dictionary<string, object>();
                    docEntry["hwnd"] = w["hwnd"];
                    docEntry["process_name"] = w["process_name"];
                    docEntry["window_title"] = w["title"];
                    if (!string.IsNullOrEmpty(cand)) docEntry["candidate_name"] = cand;
                    docEntry["resolved_path"] = resolvedPath;
                    if (!string.IsNullOrEmpty(source)) docEntry["resolution_source"] = source;
                    docEntry["z_index"] = w["z_index"];
                    outResolvedDocuments.Add(docEntry);

                    if (targetHwndInt > 0 && (long)w["hwnd_int"] == targetHwndInt && effectiveTargetWindow != null)
                    {
                        effectiveTargetWindow["resolved_path"] = resolvedPath;
                        if (!string.IsNullOrEmpty(source)) effectiveTargetWindow["resolution_source"] = source;
                    }
                }
                else
                {
                    Dictionary<string, object> unresEntry = new Dictionary<string, object>();
                    unresEntry["hwnd"] = w["hwnd"];
                    unresEntry["process_name"] = w["process_name"];
                    if (!string.IsNullOrEmpty(cat)) unresEntry["category"] = cat;
                    unresEntry["window_title"] = w["title"];
                    if (!string.IsNullOrEmpty(cand)) unresEntry["candidate_name"] = cand;
                    if (!string.IsNullOrEmpty(windowTitlePath)) unresEntry["window_title_path"] = windowTitlePath;
                    unresEntry["z_index"] = w["z_index"];
                    outUnresolvedCandidates.Add(unresEntry);
                }
            }
        }

        private string GenerateObserveSummary(Dictionary<string, object> data)
        {
            List<string> lines = new List<string>();
            lines.Add("=== OS VISION NATIVE C# OBSERVE (DPI-Aware V2 + Zero-Focus) ===");

            Dictionary<string, object> t = (Dictionary<string, object>)data["timing_ms"];
            lines.Add(string.Format(
                CultureInfo.InvariantCulture,
                "Timing: {0} ms (Win32: {1}ms, COM: {2}ms, Browser/UIA: {3}ms, Resolve: {4}ms)",
                t["total_ms"],
                t["windows_enum_ms"],
                t["explorer_office_com_ms"],
                t["browser_viewer_ctx_ms"],
                t["path_resolve_ms"]));

            Dictionary<string, object> fg = data["foreground_window"] as Dictionary<string, object>;
            if (fg != null)
            {
                string agBadge = (bool)fg["is_antigravity"] ? " [ANTIGRAVITY]" : "";
                string dlgBadge = (bool)fg["is_dialog"] ? " [FILE_DIALOG #32770]" : "";
                lines.Add(string.Format(
                    CultureInfo.InvariantCulture,
                    "Foreground: '{0}' ({1}, HWND {2}){3}{4} [Monitor {5}] Vis:{6}%",
                    fg["title"], fg["process_name"], fg["hwnd"], agBadge, dlgBadge, fg["monitor_index"], fg["visible_pct"]));
            }

            Dictionary<string, object> et = data["effective_target_window"] as Dictionary<string, object>;
            if (et != null)
            {
                string resNote = et.ContainsKey("resolved_path") && et["resolved_path"] != null
                    ? string.Format(CultureInfo.InvariantCulture, " -> Path: {0} [{1}]", et["resolved_path"], et["resolution_source"])
                    : "";
                lines.Add(string.Format(
                    CultureInfo.InvariantCulture,
                    "Target: '{0}' ({1}, HWND {2}, Z#{3}, M{4}, Vis:{5}%){6}",
                    et["title"], et["process_name"], et["hwnd"], et["z_index"], et["monitor_index"], et["visible_pct"], resNote));
            }
            else
            {
                lines.Add("Target: No external visible application window found");
            }

            List<Dictionary<string, object>> rdocs = data["resolved_documents"] as List<Dictionary<string, object>>;
            if (rdocs != null && rdocs.Count > 0)
            {
                lines.Add(string.Format(CultureInfo.InvariantCulture, "Resolved Documents ({0}):", rdocs.Count));
                for (int i = 0; i < rdocs.Count; i++)
                {
                    Dictionary<string, object> rd = rdocs[i];
                    lines.Add(string.Format(
                        CultureInfo.InvariantCulture,
                        "  - [Z#{0}] {1}: '{2}' -> {3} ({4})",
                        rd["z_index"], rd["process_name"], rd["candidate_name"], rd["resolved_path"], rd["resolution_source"]));
                }
            }

            List<Dictionary<string, object>> mons = data["monitors"] as List<Dictionary<string, object>>;
            lines.Add(string.Format(CultureInfo.InvariantCulture, "Monitors ({0}) [{1}]", mons != null ? mons.Count : 0, _dpiModeLabel));

            return string.Join("\n", lines.ToArray());
        }

        // ====================================================================
        // Selector & Snapshot Cache Utilities
        // ====================================================================
        private static int MapTargetRoleToControlTypeId(string role)
        {
            if (string.IsNullOrWhiteSpace(role)) return 0;
            switch (role.Trim().ToLowerInvariant())
            {
                case "button": return 50000;
                case "checkbox": return 50002;
                case "combobox": return 50003;
                case "edit": return 50004;
                case "listitem": return 50007;
                case "menuitem": return 50011;
                case "text": return 50020;
                case "pane": return 50033;
                default: return 0;
            }
        }

        private IntPtr FindSingleElementBySelectors(IntPtr windowHwnd, Dictionary<string, object> p)
        {
            string wantAutoId = GetStringParam(p, "automation_id", "").Trim();
            string wantName = GetStringParam(p, "name", "").Trim();
            string wantType = GetStringParam(p, "control_type", "").Trim();
            string wantContains = GetStringParam(p, "contains", "").Trim();
            string targetRole = GetStringParam(p, "target_role", "").Trim();
            string targetNameContains = GetStringParam(p, "target_name_contains", "").Trim();
            int targetIndex = Math.Max(0, GetIntParam(p, "target_index", 0));

            bool isDynamicSemantic = targetRole.Length > 0 || targetNameContains.Length > 0;
            if (wantAutoId.Length == 0 && wantName.Length == 0 && wantType.Length == 0 && wantContains.Length == 0 && !isDynamicSemantic)
            {
                return IntPtr.Zero;
            }

            IntPtr rootEl = UiaCom.ElementFromHandle(_uia2, windowHwnd);
            if (rootEl == IntPtr.Zero) return IntPtr.Zero;

            int mappedCt = isDynamicSemantic ? MapTargetRoleToControlTypeId(targetRole) : 0;
            IntPtr trueCond = (isDynamicSemantic && mappedCt > 0)
                ? UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_ControlTypePropertyId, mappedCt)
                : UiaCom.CreateTrueCondition(_uia2);
            if (trueCond == IntPtr.Zero)
            {
                trueCond = UiaCom.CreateTrueCondition(_uia2);
            }
            IntPtr arr = IntPtr.Zero;
            try
            {
                arr = UiaCom.ElementFindAll(rootEl, UiaCom.TreeScope_Subtree, trueCond);
                int len = UiaCom.GetArrayLength(arr);

                if (isDynamicSemantic)
                {
                    bool isEditRole = string.Equals(targetRole, "Edit", StringComparison.OrdinalIgnoreCase);
                    string normTargetName = targetNameContains.Length > 0 ? NormalizeSearchText(targetNameContains) : "";
                    string strippedTargetName = normTargetName.Length > 0 ? StripNaturalTargetPrefix(normTargetName) : "";
                    List<string> bilingualTargetTerms = targetNameContains.Length > 0 ? ExpandBilingualSearchTerms(targetNameContains) : null;
                    List<KeyValuePair<int, IntPtr>> scoredMatches = new List<KeyValuePair<int, IntPtr>>();
                    List<KeyValuePair<int, IntPtr>> strippedFallbackMatches = new List<KeyValuePair<int, IntPtr>>();
                    List<KeyValuePair<int, IntPtr>> bilingualFallbackMatches = new List<KeyValuePair<int, IntPtr>>();
                    IntPtr walker = (isEditRole && targetNameContains.Length == 0) ? UiaCom.GetControlViewWalker(_uia2) : IntPtr.Zero;

                    try
                    {
                        for (int i = 0; i < len; i++)
                        {
                            IntPtr el = UiaCom.GetArrayElement(arr, i);
                            if (el == IntPtr.Zero) continue;

                            if (!UiaCom.GetElementIsEnabled(el) || UiaCom.GetElementIsOffscreen(el))
                            {
                                UiaCom.SafeRelease(ref el);
                                continue;
                            }

                            int ct = UiaCom.GetElementControlType(el);
                            if (targetRole.Length > 0)
                            {
                                bool ctMatch = mappedCt > 0
                                    ? (ct == mappedCt)
                                    : string.Equals(UiaCom.ControlTypeIdToRole(ct), targetRole, StringComparison.OrdinalIgnoreCase);
                                if (!ctMatch)
                                {
                                    UiaCom.SafeRelease(ref el);
                                    continue;
                                }
                            }

                            string name = (UiaCom.GetElementName(el) ?? "").Trim();
                            int score = 0;
                            int matchTier = 0;

                            if (targetNameContains.Length > 0)
                            {
                                score = ScoreElementNameCascade(name, normTargetName, strippedTargetName, bilingualTargetTerms, out matchTier);
                                if (score <= 0)
                                {
                                    UiaCom.SafeRelease(ref el);
                                    continue;
                                }
                            }

                            if (isEditRole && targetNameContains.Length == 0)
                            {
                                bool excludedAncestor = false;
                                bool inComboBox = false;
                                if (walker != IntPtr.Zero)
                                {
                                    IntPtr cur = el;
                                    bool ownsCur = false;
                                    for (int depth = 0; depth < 6; depth++)
                                    {
                                        IntPtr par = UiaCom.WalkerGetParent(walker, cur);
                                        if (ownsCur) UiaCom.SafeRelease(ref cur);
                                        if (par == IntPtr.Zero) break;
                                        cur = par;
                                        ownsCur = true;

                                        int parCt = UiaCom.GetElementControlType(cur);
                                        // Exclude ToolBar (50021), Tree (50023), List (50008), DataGrid (50028)
                                        if (parCt == 50021 || parCt == 50023 || parCt == 50008 || parCt == 50028)
                                        {
                                            excludedAncestor = true;
                                            break;
                                        }
                                        // Prefer Edit inside ComboBox (50003)
                                        if (parCt == 50003)
                                        {
                                            inComboBox = true;
                                        }
                                    }
                                    if (ownsCur) UiaCom.SafeRelease(ref cur);
                                }

                                if (excludedAncestor)
                                {
                                    score -= 200;
                                }

                                if (UiaCom.ValueIsWritable(el)) score += 100;
                                else if (UiaCom.ValueGetCurrentValue(el) != null) score += 10;

                                if (UiaCom.GetElementIsKeyboardFocusable(el)) score += 50;
                                if (inComboBox) score += 30;
                                if (name.Length > 0) score += 20;
                            }
                            else if (isEditRole)
                            {
                                if (UiaCom.ValueIsWritable(el)) score += 100;
                                else if (UiaCom.ValueGetCurrentValue(el) != null) score += 10;
                            }

                            if (matchTier == 1)
                            {
                                strippedFallbackMatches.Add(new KeyValuePair<int, IntPtr>(score, el));
                            }
                            else if (matchTier == 2)
                            {
                                bilingualFallbackMatches.Add(new KeyValuePair<int, IntPtr>(score, el));
                            }
                            else
                            {
                                scoredMatches.Add(new KeyValuePair<int, IntPtr>(score, el));
                            }
                        }
                    }
                    finally
                    {
                        if (walker != IntPtr.Zero) UiaCom.SafeRelease(ref walker);
                    }

                    List<KeyValuePair<int, IntPtr>> activeMatches;
                    if (scoredMatches.Count > 0)
                    {
                        activeMatches = scoredMatches;
                        for (int ri = 0; ri < strippedFallbackMatches.Count; ri++)
                        {
                            IntPtr toRel = strippedFallbackMatches[ri].Value;
                            UiaCom.SafeRelease(ref toRel);
                        }
                        for (int ri = 0; ri < bilingualFallbackMatches.Count; ri++)
                        {
                            IntPtr toRel = bilingualFallbackMatches[ri].Value;
                            UiaCom.SafeRelease(ref toRel);
                        }
                    }
                    else if (strippedFallbackMatches.Count > 0)
                    {
                        activeMatches = strippedFallbackMatches;
                        for (int ri = 0; ri < bilingualFallbackMatches.Count; ri++)
                        {
                            IntPtr toRel = bilingualFallbackMatches[ri].Value;
                            UiaCom.SafeRelease(ref toRel);
                        }
                    }
                    else
                    {
                        activeMatches = bilingualFallbackMatches;
                    }

                    // Stable sort descending by score
                    List<KeyValuePair<int, KeyValuePair<int, IntPtr>>> indexed = new List<KeyValuePair<int, KeyValuePair<int, IntPtr>>>(activeMatches.Count);
                    for (int idx = 0; idx < activeMatches.Count; idx++)
                    {
                        indexed.Add(new KeyValuePair<int, KeyValuePair<int, IntPtr>>(idx, activeMatches[idx]));
                    }
                    indexed.Sort(delegate(KeyValuePair<int, KeyValuePair<int, IntPtr>> a, KeyValuePair<int, KeyValuePair<int, IntPtr>> b)
                    {
                        int cmp = b.Value.Key.CompareTo(a.Value.Key);
                        return cmp != 0 ? cmp : a.Key.CompareTo(b.Key);
                    });

                    IntPtr chosen = IntPtr.Zero;
                    for (int idx = 0; idx < indexed.Count; idx++)
                    {
                        if (idx == targetIndex)
                        {
                            chosen = indexed[idx].Value.Value;
                        }
                        else
                        {
                            IntPtr toRel = indexed[idx].Value.Value;
                            UiaCom.SafeRelease(ref toRel);
                        }
                    }
                    return chosen;
                }

                for (int i = 0; i < len; i++)
                {
                    IntPtr el = UiaCom.GetArrayElement(arr, i);
                    if (el == IntPtr.Zero) continue;

                    int ct = UiaCom.GetElementControlType(el);
                    string role = UiaCom.ControlTypeIdToRole(ct);
                    if (wantType.Length > 0 && !string.Equals(role, wantType, StringComparison.OrdinalIgnoreCase))
                    {
                        UiaCom.SafeRelease(ref el);
                        continue;
                    }

                    string autoId = UiaCom.GetElementAutomationId(el);
                    if (wantAutoId.Length > 0 && !string.Equals(autoId, wantAutoId, StringComparison.OrdinalIgnoreCase))
                    {
                        UiaCom.SafeRelease(ref el);
                        continue;
                    }

                    string name = UiaCom.GetElementName(el) ?? "";
                    if (wantName.Length > 0 &&
                        !string.Equals(name, wantName, StringComparison.OrdinalIgnoreCase) &&
                        name.IndexOf(wantName, StringComparison.OrdinalIgnoreCase) < 0 &&
                        !MatchesCascadeSingleTerm(name, wantName))
                    {
                        UiaCom.SafeRelease(ref el);
                        continue;
                    }

                    if (wantContains.Length > 0)
                    {
                        bool hit =
                            name.IndexOf(wantContains, StringComparison.OrdinalIgnoreCase) >= 0 ||
                            autoId.IndexOf(wantContains, StringComparison.OrdinalIgnoreCase) >= 0 ||
                            MatchesCascadeSingleTerm(name, wantContains);
                        if (!hit)
                        {
                            UiaCom.SafeRelease(ref el);
                            continue;
                        }
                    }

                    return el;
                }
                return IntPtr.Zero;
            }
            finally
            {
                UiaCom.SafeRelease(ref arr);
                UiaCom.SafeRelease(ref trueCond);
                UiaCom.SafeRelease(ref rootEl);
            }
        }

        private void ResetSnapshotSessionEntries(SnapshotSession session)
        {
            if (session == null) return;
            foreach (KeyValuePair<string, CachedElementEntry> kv in session.Elements)
            {
                CachedElementEntry current;
                if (_refLookup.TryGetValue(kv.Key, out current) && object.ReferenceEquals(current, kv.Value))
                {
                    _refLookup.Remove(kv.Key);
                }
            }
            for (int i = 0; i < session.Entries.Count; i++)
            {
                CachedElementEntry entry = session.Entries[i];
                if (entry != null && entry.ElementPtr != IntPtr.Zero)
                {
                    UiaCom.SafeRelease(ref entry.ElementPtr);
                }
            }
            session.Entries.Clear();
            session.Elements.Clear();
            session.UsedSemanticKeys.Clear();
            session.AnonPrefixCounters.Clear();
        }

        private SnapshotSession CreateNewSnapshotSession(IntPtr windowHwnd, bool onlyInteractive = false, bool compact = false)
        {
            while (_snapshots.Count >= MAX_SNAPSHOT_LRU)
            {
                SnapshotSession oldest = _snapshots[0];
                _snapshots.RemoveAt(0);
                foreach (KeyValuePair<string, CachedElementEntry> kv in oldest.Elements)
                {
                    CachedElementEntry current;
                    if (_refLookup.TryGetValue(kv.Key, out current) && object.ReferenceEquals(current, kv.Value))
                    {
                        _refLookup.Remove(kv.Key);
                    }
                }
                oldest.Dispose();
            }

            uint winPid = 0;
            if (windowHwnd != IntPtr.Zero && NativeMethods.IsWindow(windowHwnd))
            {
                NativeMethods.GetWindowThreadProcessId(windowHwnd, out winPid);
            }

            SnapshotSession s = new SnapshotSession();
            s.SnapshotId = _nextSnapshotId++;
            s.WindowHwnd = windowHwnd;
            s.WindowPid = winPid;
            s.OnlyInteractive = onlyInteractive;
            s.Compact = compact;
            s.CreatedUtc = DateTime.UtcNow;
            _snapshots.Add(s);
            return s;
        }

        private SnapshotSession GetOrCreateActiveSession(IntPtr windowHwnd)
        {
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                if (_snapshots[i].WindowHwnd == windowHwnd)
                {
                    return _snapshots[i];
                }
            }
            return CreateNewSnapshotSession(windowHwnd);
        }

        private static string GetRoleSemanticPrefix(string role)
        {
            string r = (role ?? "").Trim();
            switch (r)
            {
                case "Button":
                case "SplitButton":
                    return "btn";
                case "Edit":
                case "Document":
                    return "edt";
                case "Text":
                    return "txt";
                case "CheckBox":
                    return "chk";
                case "RadioButton":
                    return "rad";
                case "ComboBox":
                    return "cmb";
                case "ListItem":
                    return "itm";
                case "List":
                    return "lst";
                case "MenuItem":
                    return "mni";
                case "MenuBar":
                case "Menu":
                    return "mnu";
                case "TabItem":
                    return "tab";
                case "TreeItem":
                    return "tri";
                case "Hyperlink":
                    return "lnk";
                case "Window":
                    return "win";
                case "Pane":
                    return "pane";
                case "Group":
                    return "grp";
            }

            StringBuilder sb = new StringBuilder(4);
            for (int i = 0; i < r.Length && sb.Length < 4; i++)
            {
                char c = r[i];
                if (c >= 'A' && c <= 'Z')
                {
                    sb.Append((char)(c + 32));
                }
                else if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9'))
                {
                    sb.Append(c);
                }
            }
            return sb.Length > 0 ? sb.ToString() : "el";
        }

        private static bool HasAsciiLetter(string s)
        {
            if (string.IsNullOrEmpty(s)) return false;
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'))
                {
                    return true;
                }
            }
            return false;
        }

        private static string MapSingleSymbolSlug(string raw)
        {
            string t = (raw ?? "").Trim();
            switch (t)
            {
                case "+": return "plus";
                case "-":
                case "\u2212":
                case "\u2013":
                case "\u2014": return "minus";
                case "=": return "equal";
                case "*":
                case "\u00D7": return "multiply";
                case "/":
                case "\u00F7": return "divide";
                case "%": return "percent";
                case "\u00B1": return "plus_minus";
                case "\u221A": return "sqrt";
                default: return null;
            }
        }

        private static string BuildSemanticSlug(string raw, bool splitCamelCase)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string trimmed = raw.Trim();
            if (trimmed.Length == 0) return "";

            string sym = MapSingleSymbolSlug(trimmed);
            if (sym != null) return sym;

            string formD = trimmed.Normalize(NormalizationForm.FormD);
            StringBuilder deaccented = new StringBuilder(formD.Length);
            for (int i = 0; i < formD.Length; i++)
            {
                char ch = formD[i];
                if (CharUnicodeInfo.GetUnicodeCategory(ch) != UnicodeCategory.NonSpacingMark)
                {
                    deaccented.Append(ch);
                }
            }
            string s = deaccented.ToString();

            StringBuilder slugSb = new StringBuilder(s.Length + 8);
            bool lastWasUnderscore = true;
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                bool isAsciiUpper = (c >= 'A' && c <= 'Z');
                bool isAsciiLower = (c >= 'a' && c <= 'z');
                bool isAsciiDigit = (c >= '0' && c <= '9');

                if (splitCamelCase && isAsciiUpper && i > 0 && !lastWasUnderscore)
                {
                    char prev = s[i - 1];
                    bool prevLowerOrDigit = (prev >= 'a' && prev <= 'z') || (prev >= '0' && prev <= '9');
                    bool prevUpper = (prev >= 'A' && prev <= 'Z');
                    bool nextLower = (i + 1 < s.Length) && (s[i + 1] >= 'a' && s[i + 1] <= 'z');
                    if (prevLowerOrDigit || (prevUpper && nextLower))
                    {
                        slugSb.Append('_');
                        lastWasUnderscore = true;
                    }
                }

                if (isAsciiUpper)
                {
                    slugSb.Append((char)(c + 32));
                    lastWasUnderscore = false;
                }
                else if (isAsciiLower || isAsciiDigit)
                {
                    slugSb.Append(c);
                    lastWasUnderscore = false;
                }
                else
                {
                    if (!lastWasUnderscore && slugSb.Length > 0)
                    {
                        slugSb.Append('_');
                        lastWasUnderscore = true;
                    }
                }
            }

            string res = slugSb.ToString().Trim('_');
            if (res.Length > 28)
            {
                res = res.Substring(0, 28).TrimEnd('_');
            }
            return res;
        }

        private static string StripKnownRolePrefix(string keyLower)
        {
            if (string.IsNullOrEmpty(keyLower)) return "";
            int idx = keyLower.IndexOf('_');
            if (idx <= 0 || idx >= keyLower.Length - 1) return keyLower;
            string p = keyLower.Substring(0, idx);
            switch (p)
            {
                case "btn":
                case "edt":
                case "txt":
                case "chk":
                case "rad":
                case "cmb":
                case "itm":
                case "lst":
                case "mni":
                case "mnu":
                case "tab":
                case "tri":
                case "lnk":
                case "win":
                case "pane":
                case "grp":
                case "el":
                    return keyLower.Substring(idx + 1);
                default:
                    return keyLower;
            }
        }

        private string RegisterElementInSession(
            SnapshotSession session,
            IntPtr elementPtr,
            IntPtr windowHwnd,
            IntPtr nativeHwnd,
            string role,
            string name,
            string autoId,
            string className,
            ref int nextNodeIdx)
        {
            Marshal.AddRef(elementPtr);
            int idx = nextNodeIdx++;
            string prefix = GetRoleSemanticPrefix(role);
            string nameSlug = BuildSemanticSlug(name, true);
            string autoIdSlug = BuildSemanticSlug(autoId, true);

            bool preferAutoId =
                (string.Equals(role, "Text", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Edit", StringComparison.OrdinalIgnoreCase) ||
                 string.Equals(role, "Document", StringComparison.OrdinalIgnoreCase)) &&
                HasAsciiLetter(autoId) &&
                autoIdSlug.Length > 0;

            string chosenSlug;
            if (preferAutoId)
            {
                chosenSlug = autoIdSlug;
            }
            else if (nameSlug.Length > 0)
            {
                chosenSlug = nameSlug;
            }
            else
            {
                chosenSlug = autoIdSlug;
            }

            string semanticKey;
            if (chosenSlug.Length == 0)
            {
                int anonSeq = 1;
                if (session.AnonPrefixCounters.ContainsKey(prefix))
                {
                    anonSeq = session.AnonPrefixCounters[prefix] + 1;
                }
                while (session.UsedSemanticKeys.ContainsKey(prefix + "_" + anonSeq.ToString(CultureInfo.InvariantCulture)))
                {
                    anonSeq++;
                }
                session.AnonPrefixCounters[prefix] = anonSeq;
                semanticKey = prefix + "_" + anonSeq.ToString(CultureInfo.InvariantCulture);
                session.UsedSemanticKeys[semanticKey] = 1;
            }
            else
            {
                string baseKey = (string.Equals(chosenSlug, prefix, StringComparison.Ordinal) ||
                                  chosenSlug.StartsWith(prefix + "_", StringComparison.Ordinal))
                    ? chosenSlug
                    : (prefix + "_" + chosenSlug);

                if (!session.UsedSemanticKeys.ContainsKey(baseKey))
                {
                    session.UsedSemanticKeys[baseKey] = 1;
                    semanticKey = baseKey;
                }
                else
                {
                    int seq = session.UsedSemanticKeys[baseKey] + 1;
                    while (session.UsedSemanticKeys.ContainsKey(baseKey + "_" + seq.ToString(CultureInfo.InvariantCulture)))
                    {
                        seq++;
                    }
                    session.UsedSemanticKeys[baseKey] = seq;
                    semanticKey = baseKey + "_" + seq.ToString(CultureInfo.InvariantCulture);
                    session.UsedSemanticKeys[semanticKey] = 1;
                }
            }

            string refId = string.Format(CultureInfo.InvariantCulture, "@s{0}:{1}", session.SnapshotId, semanticKey);
            string legacyKey = "e" + idx.ToString(CultureInfo.InvariantCulture);
            string legacyRefId = string.Format(CultureInfo.InvariantCulture, "@s{0}:{1}", session.SnapshotId, legacyKey);

            CachedElementEntry entry = new CachedElementEntry();
            entry.RefId = refId;
            entry.SemanticKey = semanticKey;
            entry.LegacyKey = legacyKey;
            entry.SnapshotId = session.SnapshotId;
            entry.NodeIndex = idx;
            entry.ElementPtr = elementPtr;
            entry.WindowHwnd = windowHwnd;
            entry.NativeHwnd = nativeHwnd;
            entry.Role = role;
            entry.Name = name;
            entry.AutomationId = autoId;
            entry.ClassName = className;
            entry.NameSlug = nameSlug;
            entry.AutoIdSlug = autoIdSlug;

            session.Entries.Add(entry);
            session.Elements[refId] = entry;
            session.Elements[legacyRefId] = entry;
            _refLookup[refId] = entry;
            _refLookup[legacyRefId] = entry;
            return refId;
        }

        internal string FindOrRegisterElementInSession(
            SnapshotSession session,
            IntPtr elementPtr,
            IntPtr windowHwnd,
            IntPtr nativeHwnd,
            string role,
            string name,
            string autoId,
            string className,
            ref int nextNodeIdx)
        {
            if (session != null && session.Entries != null && session.Entries.Count > 0)
            {
                for (int i = 0; i < session.Entries.Count; i++)
                {
                    CachedElementEntry existing = session.Entries[i];
                    if (existing == null || existing.ElementPtr == IntPtr.Zero) continue;
                    if (existing.WindowHwnd != windowHwnd) continue;
                    if (!string.Equals(existing.Role, role, StringComparison.OrdinalIgnoreCase)) continue;

                    bool sameNative = (nativeHwnd != IntPtr.Zero && existing.NativeHwnd == nativeHwnd);
                    bool sameAid = (!string.IsNullOrEmpty(autoId) &&
                                    string.Equals(existing.AutomationId, autoId, StringComparison.Ordinal));
                    bool sameName = (!string.IsNullOrEmpty(name) &&
                                     string.Equals(existing.Name, name, StringComparison.Ordinal));

                    if ((sameNative && sameName) ||
                        (sameAid && sameName) ||
                        (sameNative && sameAid) ||
                        (string.IsNullOrEmpty(autoId) && nativeHwnd == IntPtr.Zero && sameName &&
                         string.Equals(existing.ClassName ?? "", className ?? "", StringComparison.Ordinal)))
                    {
                        return existing.RefId;
                    }
                }
            }
            return RegisterElementInSession(session, elementPtr, windowHwnd, nativeHwnd, role, name, autoId, className, ref nextNodeIdx);
        }

        private string RegisterPreservedElementInSession(
            SnapshotSession session,
            string preservedRefId,
            IntPtr elementPtr,
            IntPtr windowHwnd,
            IntPtr nativeHwnd,
            string role,
            string name,
            string autoId,
            string className,
            ref int nextNodeIdx)
        {
            Marshal.AddRef(elementPtr);
            int idx = nextNodeIdx++;

            string normalizedRef = NormalizeRefId(preservedRefId);
            int parsedSid;
            string parsedKey;
            string semanticKey;
            if (TryParsePrefixedRefId(normalizedRef, out parsedSid, out parsedKey))
            {
                semanticKey = parsedKey.ToLowerInvariant();
            }
            else
            {
                semanticKey = normalizedRef.TrimStart('@').ToLowerInvariant();
            }

            string nameSlug = BuildSemanticSlug(name, true);
            string autoIdSlug = BuildSemanticSlug(autoId, true);
            string legacyKey = "e" + idx.ToString(CultureInfo.InvariantCulture);
            string legacyRefId = string.Format(CultureInfo.InvariantCulture, "@s{0}:{1}", session.SnapshotId, legacyKey);

            CachedElementEntry entry = new CachedElementEntry();
            entry.RefId = normalizedRef;
            entry.SemanticKey = semanticKey;
            entry.LegacyKey = legacyKey;
            entry.SnapshotId = session.SnapshotId;
            entry.NodeIndex = idx;
            entry.ElementPtr = elementPtr;
            entry.WindowHwnd = windowHwnd;
            entry.NativeHwnd = nativeHwnd;
            entry.Role = role;
            entry.Name = name;
            entry.AutomationId = autoId;
            entry.ClassName = className;
            entry.NameSlug = nameSlug;
            entry.AutoIdSlug = autoIdSlug;

            if (!session.UsedSemanticKeys.ContainsKey(semanticKey))
            {
                session.UsedSemanticKeys[semanticKey] = 1;
            }

            session.Entries.Add(entry);
            session.Elements[normalizedRef] = entry;
            session.Elements[legacyRefId] = entry;
            _refLookup[normalizedRef] = entry;
            _refLookup[legacyRefId] = entry;
            return normalizedRef;
        }


        private static bool TryParsePrefixedRefId(string rawRefId, out int snapshotId, out string keyPart)
        {
            snapshotId = 0;
            keyPart = "";
            string s = (rawRefId ?? "").Trim();
            if (s.Length == 0) return false;
            if (s[0] == '@')
            {
                s = s.Substring(1).Trim();
            }
            if (s.Length < 3 || (s[0] != 's' && s[0] != 'S')) return false;
            int colonIdx = s.IndexOf(':');
            if (colonIdx <= 1 || colonIdx >= s.Length - 1) return false;
            string idStr = s.Substring(1, colonIdx - 1);
            int sid;
            if (!int.TryParse(idStr, NumberStyles.Integer, CultureInfo.InvariantCulture, out sid) || sid <= 0)
            {
                return false;
            }
            snapshotId = sid;
            keyPart = s.Substring(colonIdx + 1).Trim();
            return keyPart.Length > 0;
        }

        private static string NormalizeRefId(string rawRefId)
        {
            string s = (rawRefId ?? "").Trim();
            if (s.Length == 0) return "";
            int sid;
            string keyPart;
            if (TryParsePrefixedRefId(s, out sid, out keyPart))
            {
                return string.Format(CultureInfo.InvariantCulture, "@s{0}:{1}", sid, keyPart.ToLowerInvariant());
            }
            return s;
        }

        private static string GetStepOrReqRefId(Dictionary<string, object> dict)
        {
            if (dict == null) return "";
            string[] keys = new string[] { "ref_id", "ref", "id", "element_id" };
            for (int i = 0; i < keys.Length; i++)
            {
                string val = GetStringParam(dict, keys[i], "").Trim();
                if (val.Length > 0)
                {
                    string norm = NormalizeRefId(val);
                    dict["ref_id"] = norm;
                    return norm;
                }
            }
            return "";
        }

        private static ArrayList GetBatchRawSteps(Dictionary<string, object> p)
        {
            if (p == null) return null;
            ArrayList stepsArr = (p.ContainsKey("steps") && p["steps"] != null) ? AsArrayList(p["steps"]) : null;
            ArrayList actionsArr = (p.ContainsKey("actions") && p["actions"] != null) ? AsArrayList(p["actions"]) : null;
            if (stepsArr != null && (stepsArr.Count > 0 || actionsArr == null))
            {
                return stepsArr;
            }
            return actionsArr;
        }

        private static Dictionary<string, object> NormalizeBatchStep(object rawStep)
        {
            if (rawStep is string)
            {
                string rawRef = ((string)rawStep).Trim();
                if (rawRef.Length == 0) return null;
                Dictionary<string, object> norm = new Dictionary<string, object>();
                norm["op"] = "invoke";
                norm["ref_id"] = NormalizeRefId(rawRef);
                return norm;
            }
            Dictionary<string, object> dict = AsStringDict(rawStep);
            if (dict != null)
            {
                GetStepOrReqRefId(dict);
            }
            return dict;
        }

        private SnapshotSession FindSnapshotSessionById(int snapshotId)
        {
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                if (_snapshots[i].SnapshotId == snapshotId)
                {
                    return _snapshots[i];
                }
            }
            return null;
        }

        private static bool TryMatchEntryInSession(SnapshotSession session, string rawKey, out CachedElementEntry entry)
        {
            entry = null;
            if (session == null || string.IsNullOrEmpty(rawKey)) return false;

            string keyLower = rawKey.Trim().ToLowerInvariant();
            if (keyLower.Length == 0) return false;

            string fullKey = string.Format(CultureInfo.InvariantCulture, "@s{0}:{1}", session.SnapshotId, keyLower);
            if (session.Elements.TryGetValue(fullKey, out entry) && entry != null)
            {
                return true;
            }

            // Tier 1: Exact case-insensitive match on SemanticKey or LegacyKey
            for (int i = 0; i < session.Entries.Count; i++)
            {
                CachedElementEntry cand = session.Entries[i];
                if (cand == null) continue;
                if (string.Equals(cand.SemanticKey, keyLower, StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cand.LegacyKey, keyLower, StringComparison.OrdinalIgnoreCase))
                {
                    entry = cand;
                    return true;
                }
            }

            // Tier 2: Exact case-insensitive match on AutomationId or Name
            for (int i = 0; i < session.Entries.Count; i++)
            {
                CachedElementEntry cand = session.Entries[i];
                if (cand == null) continue;
                if ((!string.IsNullOrEmpty(cand.AutomationId) && string.Equals(cand.AutomationId, rawKey, StringComparison.OrdinalIgnoreCase)) ||
                    (!string.IsNullOrEmpty(cand.Name) && string.Equals(cand.Name, rawKey, StringComparison.OrdinalIgnoreCase)))
                {
                    entry = cand;
                    return true;
                }
            }

            // Tier 3: Normalized slug match (handles omitted/different prefix or AutomationId vs Name slug)
            string keySlug = BuildSemanticSlug(rawKey, true);
            string strippedKey = StripKnownRolePrefix(keyLower);
            string strippedSlug = StripKnownRolePrefix(keySlug);

            for (int i = 0; i < session.Entries.Count; i++)
            {
                CachedElementEntry cand = session.Entries[i];
                if (cand == null) continue;
                string rolePrefix = GetRoleSemanticPrefix(cand.Role);
                string prefixedNameSlug = !string.IsNullOrEmpty(cand.NameSlug) ? (rolePrefix + "_" + cand.NameSlug) : "";
                string prefixedAutoSlug = !string.IsNullOrEmpty(cand.AutoIdSlug) ? (rolePrefix + "_" + cand.AutoIdSlug) : "";

                if ((!string.IsNullOrEmpty(cand.NameSlug) &&
                     (string.Equals(cand.NameSlug, keyLower, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(cand.NameSlug, keySlug, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(cand.NameSlug, strippedKey, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(cand.NameSlug, strippedSlug, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(prefixedNameSlug, keyLower, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(prefixedNameSlug, keySlug, StringComparison.OrdinalIgnoreCase))) ||
                    (!string.IsNullOrEmpty(cand.AutoIdSlug) &&
                     (string.Equals(cand.AutoIdSlug, keyLower, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(cand.AutoIdSlug, keySlug, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(cand.AutoIdSlug, strippedKey, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(cand.AutoIdSlug, strippedSlug, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(prefixedAutoSlug, keyLower, StringComparison.OrdinalIgnoreCase) ||
                      string.Equals(prefixedAutoSlug, keySlug, StringComparison.OrdinalIgnoreCase))))
                {
                    entry = cand;
                    return true;
                }
            }

            return false;
        }

        private bool TryResolveRefEntry(string rawRefId, out CachedElementEntry entry)
        {
            return TryResolveRefEntry(rawRefId, IntPtr.Zero, out entry);
        }

        private bool TryResolveRefEntry(string rawRefId, IntPtr hintHwnd, out CachedElementEntry entry)
        {
            entry = null;
            string trimmed = (rawRefId ?? "").Trim();
            if (trimmed.Length == 0) return false;

            int sid;
            string keyPart;
            if (TryParsePrefixedRefId(trimmed, out sid, out keyPart))
            {
                string norm = string.Format(CultureInfo.InvariantCulture, "@s{0}:{1}", sid, keyPart.ToLowerInvariant());
                if (_refLookup.TryGetValue(norm, out entry) && entry != null)
                {
                    return true;
                }
                SnapshotSession targetSession = FindSnapshotSessionById(sid);
                if (targetSession != null && TryMatchEntryInSession(targetSession, keyPart, out entry))
                {
                    return true;
                }
                // Fallback: if snapshot sid was evicted or mismatched, search latest valid sessions by keyPart
                return TryResolveBareRefInSessions(keyPart, hintHwnd, out entry);
            }

            string bareKey = trimmed.StartsWith("@", StringComparison.Ordinal) ? trimmed.Substring(1).Trim() : trimmed;
            return TryResolveBareRefInSessions(bareKey, hintHwnd, out entry);
        }

        private bool TryResolveBareRefInSessions(string bareKey, IntPtr hintHwnd, out CachedElementEntry entry)
        {
            entry = null;
            if (string.IsNullOrEmpty(bareKey) || _snapshots.Count == 0) return false;

            uint hintPid = 0;
            if (hintHwnd != IntPtr.Zero && NativeMethods.IsWindow(hintHwnd))
            {
                NativeMethods.GetWindowThreadProcessId(hintHwnd, out hintPid);
            }

            // 1. If hintHwnd is provided, search sessions matching hintHwnd first (newest to oldest)
            if (hintHwnd != IntPtr.Zero)
            {
                for (int i = _snapshots.Count - 1; i >= 0; i--)
                {
                    SnapshotSession s = _snapshots[i];
                    if (s.WindowHwnd == hintHwnd && TryMatchEntryInSession(s, bareKey, out entry))
                    {
                        return true;
                    }
                }
                if (hintPid != 0)
                {
                    for (int i = _snapshots.Count - 1; i >= 0; i--)
                    {
                        SnapshotSession s = _snapshots[i];
                        if (s.WindowPid == hintPid && s.WindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(s.WindowHwnd) &&
                            TryMatchEntryInSession(s, bareKey, out entry))
                        {
                            return true;
                        }
                    }
                }
            }

            // 2. Search newest to oldest sessions whose WindowHwnd is still a live window
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                SnapshotSession s = _snapshots[i];
                if (s.WindowHwnd != IntPtr.Zero && NativeMethods.IsWindow(s.WindowHwnd) &&
                    TryMatchEntryInSession(s, bareKey, out entry))
                {
                    return true;
                }
            }

            // 3. Final fallback across any remaining sessions
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                SnapshotSession s = _snapshots[i];
                if (TryMatchEntryInSession(s, bareKey, out entry))
                {
                    return true;
                }
            }

            return false;
        }

        private bool TryResolveSnapshotSessionFromRefId(string rawRefId, out SnapshotSession session)
        {
            session = null;
            string s = (rawRefId ?? "").Trim();
            if (s.Length == 0) return false;

            int sid;
            string keyPart;
            if (TryParsePrefixedRefId(s, out sid, out keyPart))
            {
                session = FindSnapshotSessionById(sid);
                if (session != null) return true;
            }

            if (s.StartsWith("@", StringComparison.Ordinal))
            {
                s = s.Substring(1).Trim();
            }
            if (s.Length >= 2 && (s[0] == 's' || s[0] == 'S'))
            {
                int colonIdx = s.IndexOf(':');
                string idPart = colonIdx > 1 ? s.Substring(1, colonIdx - 1) : s.Substring(1);
                if (int.TryParse(idPart, NumberStyles.Integer, CultureInfo.InvariantCulture, out sid))
                {
                    session = FindSnapshotSessionById(sid);
                    if (session != null) return true;
                }
            }

            CachedElementEntry resolvedEntry;
            if (TryResolveRefEntry(rawRefId, out resolvedEntry) && resolvedEntry != null)
            {
                session = FindSnapshotSessionById(resolvedEntry.SnapshotId);
                if (session != null) return true;
            }

            return false;
        }

        private IntPtr ResolveHwndFromRefId(string rawRefId)
        {
            CachedElementEntry entry;
            if (TryResolveRefEntry(rawRefId, out entry) && entry.WindowHwnd != IntPtr.Zero)
            {
                return entry.WindowHwnd;
            }
            SnapshotSession session;
            if (TryResolveSnapshotSessionFromRefId(rawRefId, out session) && session.WindowHwnd != IntPtr.Zero)
            {
                return session.WindowHwnd;
            }
            return IntPtr.Zero;
        }

        private IntPtr ResolveBatchFallbackHwnd(ArrayList rawSteps)
        {
            if (rawSteps == null) return IntPtr.Zero;
            for (int i = 0; i < rawSteps.Count; i++)
            {
                Dictionary<string, object> step = NormalizeBatchStep(rawSteps[i]);
                if (step == null) continue;

                IntPtr stepHwnd = ResolveWindowHwnd(step);
                if (stepHwnd != IntPtr.Zero)
                {
                    return stepHwnd;
                }

                string stepRef = GetStepOrReqRefId(step);
                if (!string.IsNullOrWhiteSpace(stepRef))
                {
                    IntPtr refHwnd = ResolveHwndFromRefId(stepRef);
                    if (refHwnd != IntPtr.Zero)
                    {
                        return refHwnd;
                    }
                }
            }
            return IntPtr.Zero;
        }

        private SnapshotSession ResolveSourceSnapshotSession(Dictionary<string, object> p, string sourceRefId, IntPtr targetHwnd)
        {
            SnapshotSession session;
            if (!string.IsNullOrWhiteSpace(sourceRefId) && TryResolveSnapshotSessionFromRefId(sourceRefId, out session))
            {
                return session;
            }

            if (p != null)
            {
                string topRef = GetStepOrReqRefId(p);
                if (topRef.Length > 0 && TryResolveSnapshotSessionFromRefId(topRef, out session))
                {
                    return session;
                }

                ArrayList rawSteps = GetBatchRawSteps(p);
                if (rawSteps != null)
                {
                    for (int i = rawSteps.Count - 1; i >= 0; i--)
                    {
                        Dictionary<string, object> step = NormalizeBatchStep(rawSteps[i]);
                        if (step == null) continue;
                        string stepRef = GetStepOrReqRefId(step);
                        if (stepRef.Length > 0 && TryResolveSnapshotSessionFromRefId(stepRef, out session))
                        {
                            return session;
                        }
                    }
                }
            }

            if (targetHwnd != IntPtr.Zero && _snapshots.Count > 0)
            {
                SnapshotSession bestByHwnd = null;
                for (int i = _snapshots.Count - 1; i >= 0; i--)
                {
                    SnapshotSession s = _snapshots[i];
                    if (s.WindowHwnd == targetHwnd)
                    {
                        if (bestByHwnd == null || s.SnapshotId > bestByHwnd.SnapshotId)
                        {
                            bestByHwnd = s;
                        }
                    }
                }
                if (bestByHwnd != null)
                {
                    return bestByHwnd;
                }

                uint targetPid = 0;
                if (NativeMethods.IsWindow(targetHwnd))
                {
                    NativeMethods.GetWindowThreadProcessId(targetHwnd, out targetPid);
                }
                if (targetPid != 0)
                {
                    for (int i = _snapshots.Count - 1; i >= 0; i--)
                    {
                        SnapshotSession s = _snapshots[i];
                        if (s.WindowPid == targetPid && s.WindowHwnd == targetHwnd)
                        {
                            return s;
                        }
                    }
                }
            }

            return null;
        }

        private static readonly string[] SnapshotAfterInheritedKeys = new string[]
        {
            "target",
            "shell_target",
            "class_name",
            "exclude_harness",
            "exclude_antigravity",
            "auto_restore_minimized",
            "max_depth",
            "max_nodes",
            "max_bytes",
            "only_interactive",
            "interactive_only",
            "include_patterns",
            "compact",
            "filter_types",
            "process",
            "process_name",
            "filter_process",
            "title",
            "title_contains",
            "filter_title"
        };

        private IntPtr FindLargestVisibleTopLevelWindowByPid(int pid, bool excludeHarness)
        {
            if (pid <= 0) return IntPtr.Zero;
            List<Dictionary<string, object>> wins = GetVisibleTopLevelWindowsByPid(pid);
            IntPtr bestHwnd = IntPtr.Zero;
            long bestArea = -1;
            for (int i = 0; i < wins.Count; i++)
            {
                Dictionary<string, object> w = wins[i];
                string cls = w.ContainsKey("class_name") && w["class_name"] != null ? w["class_name"].ToString() : "";
                if (string.Equals(cls, "SysShadow", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "tooltips_class32", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }
                string title = w.ContainsKey("title") && w["title"] != null ? w["title"].ToString().Trim() : "";
                if (title.Length == 0)
                {
                    continue;
                }
                IntPtr h = w.ContainsKey("hwnd") && w["hwnd"] != null ? ParseHwndValue(w["hwnd"]) : IntPtr.Zero;
                if (h == IntPtr.Zero || !NativeMethods.IsWindow(h) || !NativeMethods.IsWindowVisible(h))
                {
                    continue;
                }
                if (excludeHarness && IsWindowAntigravity(h))
                {
                    continue;
                }
                Dictionary<string, object> r = w.ContainsKey("rect") ? AsStringDict(w["rect"]) : null;
                int rw = (r != null && r.ContainsKey("width") && r["width"] != null) ? Convert.ToInt32(r["width"], CultureInfo.InvariantCulture) : 0;
                int rh = (r != null && r.ContainsKey("height") && r["height"] != null) ? Convert.ToInt32(r["height"], CultureInfo.InvariantCulture) : 0;
                long area = (long)rw * (long)rh;
                if (area > bestArea)
                {
                    bestArea = area;
                    bestHwnd = h;
                }
            }
            return bestHwnd;
        }

        private static void DeduplicateRedundantItemWrappers(List<CollectedSnapshotNode> nodes)
        {
            if (nodes == null || nodes.Count < 2)
            {
                return;
            }

            List<CollectedSnapshotNode> kept = new List<CollectedSnapshotNode>(nodes.Count);
            int i = 0;
            while (i < nodes.Count)
            {
                CollectedSnapshotNode p = nodes[i];
                bool suppress = false;

                if (i + 1 < nodes.Count &&
                    (string.Equals(p.Role, "ListItem", StringComparison.OrdinalIgnoreCase) ||
                     string.Equals(p.Role, "DataItem", StringComparison.OrdinalIgnoreCase)) &&
                    !string.IsNullOrWhiteSpace(p.Name) &&
                    p.Width > 0 && p.Height > 0 &&
                    (string.IsNullOrEmpty(p.ActString) ||
                     string.Equals(p.ActString, "MSAA", StringComparison.OrdinalIgnoreCase)))
                {
                    CollectedSnapshotNode c = nodes[i + 1];
                    if (c.IsInteractiveStrict &&
                        !string.IsNullOrWhiteSpace(c.Name) &&
                        string.Equals(p.Name.Trim(), c.Name.Trim(), StringComparison.OrdinalIgnoreCase))
                    {
                        bool cInsideP =
                            c.Bounds.Left >= p.Bounds.Left - 6 &&
                            c.Bounds.Top >= p.Bounds.Top - 6 &&
                            c.Bounds.Right <= p.Bounds.Right + 6 &&
                            c.Bounds.Bottom <= p.Bounds.Bottom + 6;
                        long pArea = (long)p.Width * (long)p.Height;
                        long cArea = (long)Math.Max(0, c.Width) * (long)Math.Max(0, c.Height);
                        bool areaOverlapOk = pArea > 0 && (cArea * 100L >= pArea * 45L);

                        bool nextAlsoInsideP = false;
                        if (i + 2 < nodes.Count)
                        {
                            CollectedSnapshotNode n2 = nodes[i + 2];
                            if (n2.Width > 0 && n2.Height > 0 &&
                                n2.Bounds.Left >= p.Bounds.Left - 2 &&
                                n2.Bounds.Top >= p.Bounds.Top - 2 &&
                                n2.Bounds.Right <= p.Bounds.Right + 2 &&
                                n2.Bounds.Bottom <= p.Bounds.Bottom + 2)
                            {
                                nextAlsoInsideP = true;
                            }
                        }

                        if (cInsideP && areaOverlapOk && !nextAlsoInsideP)
                        {
                            suppress = true;
                        }
                    }
                }

                if (suppress)
                {
                    IntPtr ptr = p.ElementPtr;
                    UiaCom.SafeRelease(ref ptr);
                    p.ElementPtr = IntPtr.Zero;
                }
                else
                {
                    kept.Add(p);
                }
                i++;
            }

            if (kept.Count != nodes.Count)
            {
                nodes.Clear();
                nodes.AddRange(kept);
            }
        }

        private Dictionary<string, object> BuildSnapshotAfterResult(Dictionary<string, object> p, IntPtr fallbackHwnd, string sourceRefId = null)
        {
            Dictionary<string, object> snapOpts = new Dictionary<string, object>();
            if (p != null)
            {
                for (int i = 0; i < SnapshotAfterInheritedKeys.Length; i++)
                {
                    string key = SnapshotAfterInheritedKeys[i];
                    if (p.ContainsKey(key) && p[key] != null)
                    {
                        snapOpts[key] = p[key];
                    }
                }
                if (p.ContainsKey("snapshot_after_options") && p["snapshot_after_options"] != null)
                {
                    Dictionary<string, object> providedOpts = AsStringDict(p["snapshot_after_options"]);
                    if (providedOpts != null)
                    {
                        foreach (KeyValuePair<string, object> kv in providedOpts)
                        {
                            if (kv.Value != null)
                            {
                                snapOpts[kv.Key] = kv.Value;
                            }
                        }
                    }
                }
            }

            if (p != null)
            {
                if (p.ContainsKey("snapshot_only_interactive") && p["snapshot_only_interactive"] != null)
                {
                    snapOpts["interactive_only"] = GetBoolParam(p, "snapshot_only_interactive", true);
                }
                if (p.ContainsKey("snapshot_compact") && p["snapshot_compact"] != null)
                {
                    snapOpts["compact"] = GetBoolParam(p, "snapshot_compact", true);
                }
                if (p.ContainsKey("snapshot_diff") && p["snapshot_diff"] != null && !snapOpts.ContainsKey("diff"))
                {
                    snapOpts["diff"] = GetBoolParam(p, "snapshot_diff", true);
                }
            }

            bool hasExplicitFilter =
                (snapOpts.ContainsKey("only_interactive") && GetBoolParam(snapOpts, "only_interactive", false)) ||
                (snapOpts.ContainsKey("interactive_only") && GetBoolParam(snapOpts, "interactive_only", false)) ||
                (snapOpts.ContainsKey("filter_text") && GetStringParam(snapOpts, "filter_text", "").Trim().Length > 0) ||
                (snapOpts.ContainsKey("region") && snapOpts["region"] != null) ||
                (snapOpts.ContainsKey("filter_types") && snapOpts["filter_types"] != null);

            if (!snapOpts.ContainsKey("compact"))
            {
                snapOpts["compact"] = true;
            }
            if (!snapOpts.ContainsKey("max_bytes"))
            {
                snapOpts["max_bytes"] = 8192;
            }
            if (!snapOpts.ContainsKey("diff") && !hasExplicitFilter)
            {
                snapOpts["diff"] = true;
            }

            bool hasExplicitHwnd = snapOpts.ContainsKey("hwnd") && ParseHwndValue(snapOpts["hwnd"]) != IntPtr.Zero;
            if (!hasExplicitHwnd && ResolveWindowHwnd(snapOpts) == IntPtr.Zero && fallbackHwnd != IntPtr.Zero)
            {
                snapOpts["hwnd"] = FormatHwnd(fallbackHwnd);
            }

            IntPtr candidateHwnd = IntPtr.Zero;
            if (snapOpts.ContainsKey("hwnd") && snapOpts["hwnd"] != null)
            {
                candidateHwnd = ParseHwndValue(snapOpts["hwnd"]);
            }
            if (candidateHwnd == IntPtr.Zero)
            {
                candidateHwnd = ResolveWindowHwnd(snapOpts);
            }
            if (candidateHwnd == IntPtr.Zero)
            {
                candidateHwnd = fallbackHwnd;
            }

            if (candidateHwnd == IntPtr.Zero || !NativeMethods.IsWindow(candidateHwnd) || !NativeMethods.IsWindowVisible(candidateHwnd))
            {
                int fallbackPid = 0;
                IntPtr pidProbe = (candidateHwnd != IntPtr.Zero) ? candidateHwnd : fallbackHwnd;
                if (pidProbe != IntPtr.Zero && NativeMethods.IsWindow(pidProbe))
                {
                    uint wp = 0;
                    NativeMethods.GetWindowThreadProcessId(pidProbe, out wp);
                    if (wp != 0)
                    {
                        fallbackPid = (int)wp;
                    }
                }
                if (fallbackPid <= 0 && p != null && p.ContainsKey("_fallback_pid") && p["_fallback_pid"] != null)
                {
                    int internalPid = GetIntParam(p, "_fallback_pid", 0);
                    if (internalPid > 0)
                    {
                        fallbackPid = internalPid;
                    }
                }
                if (fallbackPid <= 0)
                {
                    SnapshotSession srcSession = ResolveSourceSnapshotSession(p, sourceRefId, pidProbe);
                    if (srcSession != null && srcSession.WindowPid != 0)
                    {
                        fallbackPid = (int)srcSession.WindowPid;
                    }
                }

                if (fallbackPid > 0)
                {
                    IntPtr mainPidHwnd = FindLargestVisibleTopLevelWindowByPid(fallbackPid, GetExcludeHarnessParam(snapOpts, true));
                    if (mainPidHwnd != IntPtr.Zero)
                    {
                        snapOpts["hwnd"] = FormatHwnd(mainPidHwnd);
                    }
                }
            }

            try
            {
                return HandleSnapshot(snapOpts);
            }
            catch (Exception ex)
            {
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["error"] = ex.Message;
                return errRes;
            }
        }

    }
}
