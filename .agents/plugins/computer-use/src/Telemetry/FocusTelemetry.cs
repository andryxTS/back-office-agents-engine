// ============================================================================
// Module 9/9: Telemetry/FocusTelemetry.cs
// Anti-Hallucination Telemetry, Z-Order, 2D Occlusion, Monitors & Window Resolution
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
    public sealed class FocusStealEvent
    {
        public string Hwnd;
        public string Process;
        public string Title;

        public Dictionary<string, object> ToDictionary()
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["hwnd"] = Hwnd ?? "";
            d["process"] = Process ?? "";
            d["title"] = Title ?? "";
            return d;
        }
    }

    public sealed class FocusWatchResult
    {
        public int FocusStealCount;
        public List<FocusStealEvent> FocusStealEvents = new List<FocusStealEvent>();
    }

    // ========================================================================
    // Real-Time Foreground Change Monitor via SetWinEventHook (Dedicated Pump)
    // ========================================================================
    public sealed class FocusTelemetry : IDisposable
    {
        private const uint WM_APP_FLUSH = 0x8002;
        private const int MAX_STEAL_EVENTS = 5;

        private readonly object _watchLock = new object();
        private readonly ManualResetEvent _readyEvent = new ManualResetEvent(false);
        private readonly AutoResetEvent _flushDoneEvent = new AutoResetEvent(false);

        private Thread _pumpThread;
        private uint _pumpThreadId = 0;
        private IntPtr _hookHandle = IntPtr.Zero;
        private IntPtr _showHookHandle = IntPtr.Zero;
        private NativeMethods.WinEventDelegate _winEventDelegate;
        private GCHandle _winEventDelegateHandle;
        private volatile bool _hookActive = false;
        private int _disposed = 0;

        private bool _watching = false;
        private IntPtr _initialForegroundHwnd = IntPtr.Zero;
        private IntPtr _allowedForegroundHwnd = IntPtr.Zero;
        private uint _allowedForegroundPid = 0;
        private bool _physicalExpected = false;
        private int _focusStealCount = 0;
        private readonly List<FocusStealEvent> _focusStealEvents = new List<FocusStealEvent>();

        private volatile bool _launchGuardActive = false;
        private uint _launchGuardPid = 0;
        private string _launchGuardProcBaseName = "";
        private IntPtr _launchGuardUserFgHwnd = IntPtr.Zero;
        private long _launchGuardExpiresUtcTicks = 0;
        private long _launchGuardHardCapUtcTicks = 0;

        private IntPtr _userPinnedHwnd = IntPtr.Zero;
        private uint _userPinnedPid = 0;

        private static readonly HashSet<string> SystemOrTransientWindowClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "TaskListThumbnailWnd",
            "TaskListOverlayWnd",
            "XamlExplorerHostIslandWindow",
            "MultitaskingViewFrame",
            "NotifyIconOverflowWindow",
            "TopLevelWindowForOverflowXamlIsland",
            "Shell_InputSwitchTopLevelWindow",
            "tooltips_class32",
            "SysShadow",
            "#32768",
            "DropDown",
            "ComboLBox",
            "Microsoft.UI.Content.PopupWindowSiteBridge",
            "Xaml_WindowedPopupClass",
            "Progman",
            "WorkerW"
        };

        private static IntPtr ResolveRootHwnd(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return IntPtr.Zero;
            IntPtr root = NativeMethods.GetAncestor(hwnd, NativeMethods.GA_ROOT);
            return root != IntPtr.Zero ? root : hwnd;
        }

        private static bool IsSystemOrTransientWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            try
            {
                string cls = NativeMethods.GetWindowClass(hwnd);
                return !string.IsNullOrEmpty(cls) && SystemOrTransientWindowClasses.Contains(cls);
            }
            catch
            {
                return false;
            }
        }

        public void MarkUserPinnedForeground(IntPtr hwnd)
        {
            if (_disposed != 0 || hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd))
            {
                return;
            }
            IntPtr root = ResolveRootHwnd(hwnd);
            if (root == IntPtr.Zero || !NativeMethods.IsWindow(root))
            {
                return;
            }
            uint pid = 0;
            try
            {
                NativeMethods.GetWindowThreadProcessId(root, out pid);
            }
            catch
            {
            }
            lock (_watchLock)
            {
                _userPinnedHwnd = root;
                _userPinnedPid = pid;
            }
        }

        public void ClearUserPinnedForeground()
        {
            lock (_watchLock)
            {
                _userPinnedHwnd = IntPtr.Zero;
                _userPinnedPid = 0;
            }
        }

        public bool IsUserPinnedForeground(IntPtr hwnd)
        {
            if (_disposed != 0 || hwnd == IntPtr.Zero)
            {
                return false;
            }
            IntPtr pinnedHwnd;
            uint pinnedPid;
            lock (_watchLock)
            {
                pinnedHwnd = _userPinnedHwnd;
                pinnedPid = _userPinnedPid;
            }
            if (pinnedHwnd == IntPtr.Zero)
            {
                return false;
            }
            if (!NativeMethods.IsWindow(pinnedHwnd))
            {
                ClearUserPinnedForeground();
                return false;
            }
            if (hwnd == pinnedHwnd)
            {
                return true;
            }
            IntPtr root = ResolveRootHwnd(hwnd);
            if (root == pinnedHwnd)
            {
                return true;
            }
            if (pinnedPid != 0 && NativeMethods.IsWindow(root))
            {
                uint evPid = 0;
                try
                {
                    NativeMethods.GetWindowThreadProcessId(root, out evPid);
                    if (evPid == pinnedPid)
                    {
                        return true;
                    }
                }
                catch
                {
                }
            }
            return false;
        }

        public bool IsHookActive
        {
            get { return _hookActive; }
        }

        public bool IsLaunchBackgroundGuardActive
        {
            get
            {
                lock (_watchLock)
                {
                    return _launchGuardActive && DateTime.UtcNow.Ticks <= _launchGuardExpiresUtcTicks;
                }
            }
        }

        public FocusTelemetry()
        {
            _winEventDelegate = new NativeMethods.WinEventDelegate(OnWinEvent);
            _winEventDelegateHandle = GCHandle.Alloc(_winEventDelegate);

            _pumpThread = new Thread(new ThreadStart(PumpThreadMain));
            _pumpThread.IsBackground = true;
            _pumpThread.Name = "ComputerUseFocusTelemetryPump";
            _pumpThread.Start();

            try
            {
                _readyEvent.WaitOne(250);
            }
            catch
            {
            }
        }

        public void BeginFocusWatch(IntPtr allowedForegroundHwnd, bool physicalExpected)
        {
            if (_disposed != 0) return;

            // Drain any stale EVENT_SYSTEM_FOREGROUND queued before this operation started
            FlushPumpQueue(20);

            IntPtr currentFg = NativeMethods.GetForegroundWindow();
            uint allowedPid = 0;
            if (allowedForegroundHwnd != IntPtr.Zero && NativeMethods.IsWindow(allowedForegroundHwnd))
            {
                NativeMethods.GetWindowThreadProcessId(allowedForegroundHwnd, out allowedPid);
            }

            bool clearedLaunchGuard = false;
            lock (_watchLock)
            {
                if (physicalExpected)
                {
                    if (_launchGuardActive)
                    {
                        clearedLaunchGuard = true;
                    }
                    _launchGuardActive = false;
                    _launchGuardPid = 0;
                    _launchGuardProcBaseName = "";
                    _launchGuardUserFgHwnd = IntPtr.Zero;
                    _launchGuardExpiresUtcTicks = 0;
                    _launchGuardHardCapUtcTicks = 0;
                }
                _initialForegroundHwnd = currentFg;
                _allowedForegroundHwnd = allowedForegroundHwnd;
                _allowedForegroundPid = allowedPid;
                _physicalExpected = physicalExpected;
                _focusStealCount = 0;
                _focusStealEvents.Clear();
                _watching = true;
            }
            if (clearedLaunchGuard)
            {
                InputLockGuard.SetPassiveMouseObserver(false);
            }
        }

        public void RegisterLaunchBackgroundGuard(uint pid, string procBaseName, IntPtr userFgHwnd, int ttlMs = 35000)
        {
            if (_disposed != 0 || userFgHwnd == IntPtr.Zero || !NativeMethods.IsWindow(userFgHwnd))
            {
                return;
            }
            string cleanProc = (procBaseName ?? "").Trim();
            if (cleanProc.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            {
                cleanProc = cleanProc.Substring(0, cleanProc.Length - 4);
            }
            if (pid == 0 && cleanProc.Length == 0)
            {
                return;
            }
            if (ttlMs < 500) ttlMs = 500;
            if (ttlMs > 60000) ttlMs = 60000;

            long nowTicks = DateTime.UtcNow.Ticks;
            long hardCapMs = Math.Max(50000L, (long)ttlMs);

            lock (_watchLock)
            {
                _launchGuardPid = pid;
                _launchGuardProcBaseName = cleanProc;
                _launchGuardUserFgHwnd = userFgHwnd;
                _launchGuardExpiresUtcTicks = nowTicks + (long)ttlMs * TimeSpan.TicksPerMillisecond;
                _launchGuardHardCapUtcTicks = nowTicks + hardCapMs * TimeSpan.TicksPerMillisecond;
                _launchGuardActive = true;
            }
            InputLockGuard.SetPassiveMouseObserver(true);
        }

        public void UpdateLaunchBackgroundGuardPid(uint pid)
        {
            if (_disposed != 0 || pid == 0)
            {
                return;
            }
            lock (_watchLock)
            {
                if (_launchGuardActive && _launchGuardPid == 0)
                {
                    _launchGuardPid = pid;
                }
            }
        }

        public void ClearLaunchBackgroundGuard()
        {
            lock (_watchLock)
            {
                _launchGuardActive = false;
                _launchGuardPid = 0;
                _launchGuardProcBaseName = "";
                _launchGuardUserFgHwnd = IntPtr.Zero;
                _launchGuardExpiresUtcTicks = 0;
                _launchGuardHardCapUtcTicks = 0;
            }
            InputLockGuard.SetPassiveMouseObserver(false);
        }

        public FocusWatchResult EndFocusWatch()
        {
            if (_disposed == 0)
            {
                // Flush queued EVENT_SYSTEM_FOREGROUND notifications generated during the operation
                FlushPumpQueue(35);
            }

            FocusWatchResult result = new FocusWatchResult();
            lock (_watchLock)
            {
                result.FocusStealCount = _focusStealCount;
                for (int i = 0; i < _focusStealEvents.Count; i++)
                {
                    result.FocusStealEvents.Add(_focusStealEvents[i]);
                }
                _watching = false;
                _focusStealCount = 0;
                _focusStealEvents.Clear();
            }
            return result;
        }

        private void FlushPumpQueue(int timeoutMs)
        {
            if (!_hookActive || _disposed != 0) return;
            uint tid = _pumpThreadId;
            if (tid == 0 || Thread.CurrentThread == _pumpThread) return;

            try
            {
                _flushDoneEvent.Reset();
                if (NativeMethods.PostThreadMessage(tid, WM_APP_FLUSH, IntPtr.Zero, IntPtr.Zero))
                {
                    _flushDoneEvent.WaitOne(timeoutMs);
                }
            }
            catch
            {
            }
        }

        private void PumpThreadMain()
        {
            try
            {
                // Force creation of Win32 message queue before exposing thread ID / signaling ready
                NativeMethods.MSG initMsg;
                NativeMethods.PeekMessage(out initMsg, IntPtr.Zero, 0, 0, NativeMethods.PM_NOREMOVE);
                _pumpThreadId = NativeMethods.GetCurrentThreadId();

                _hookHandle = NativeMethods.SetWinEventHook(
                    NativeMethods.EVENT_SYSTEM_FOREGROUND,
                    NativeMethods.EVENT_SYSTEM_FOREGROUND,
                    IntPtr.Zero,
                    _winEventDelegate,
                    0,
                    0,
                    NativeMethods.WINEVENT_OUTOFCONTEXT);

                _showHookHandle = NativeMethods.SetWinEventHook(
                    NativeMethods.EVENT_OBJECT_SHOW,
                    NativeMethods.EVENT_OBJECT_SHOW,
                    IntPtr.Zero,
                    _winEventDelegate,
                    0,
                    0,
                    NativeMethods.WINEVENT_OUTOFCONTEXT);

                _hookActive = (_hookHandle != IntPtr.Zero);
                _readyEvent.Set();

                if (_hookHandle == IntPtr.Zero)
                {
                    return;
                }

                NativeMethods.MSG msg;
                while (NativeMethods.GetMessage(out msg, IntPtr.Zero, 0, 0) > 0)
                {
                    if (msg.message == NativeMethods.WM_QUIT)
                    {
                        break;
                    }
                    if (msg.message == WM_APP_FLUSH)
                    {
                        try { _flushDoneEvent.Set(); } catch { }
                        continue;
                    }
                    NativeMethods.TranslateMessage(ref msg);
                    NativeMethods.DispatchMessage(ref msg);
                }
            }
            catch
            {
                try { _readyEvent.Set(); } catch { }
            }
            finally
            {
                if (_showHookHandle != IntPtr.Zero)
                {
                    try { NativeMethods.UnhookWinEvent(_showHookHandle); } catch { }
                    _showHookHandle = IntPtr.Zero;
                }
                if (_hookHandle != IntPtr.Zero)
                {
                    try { NativeMethods.UnhookWinEvent(_hookHandle); } catch { }
                    _hookHandle = IntPtr.Zero;
                }
                _hookActive = false;
                _pumpThreadId = 0;

                try { _flushDoneEvent.Set(); } catch { }

                if (_winEventDelegateHandle.IsAllocated)
                {
                    try { _winEventDelegateHandle.Free(); } catch { }
                }
                GC.KeepAlive(_winEventDelegate);
            }
        }

        private static bool IsPointInWindowRect(IntPtr hwnd, NativeMethods.POINT pt)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            NativeMethods.RECT rc;
            if (!NativeMethods.GetWindowRect(hwnd, out rc)) return false;
            return pt.X >= rc.Left && pt.X <= rc.Right && pt.Y >= rc.Top && pt.Y <= rc.Bottom;
        }

        private static bool IsUserIntentionalActivation(IntPtr hwnd)
        {
            try
            {
                long nowMs = InputLockGuard.GetNowTickMs();
                long clickTicks;
                int clickX;
                int clickY;
                bool wasTaskbarOrPreview;
                InputLockGuard.GetLastUserMouseClick(out clickTicks, out clickX, out clickY, out wasTaskbarOrPreview);
                if (clickTicks > 0)
                {
                    long clickAgeMs = nowMs - clickTicks;
                    if (clickAgeMs >= 0 && clickAgeMs <= 800)
                    {
                        if (wasTaskbarOrPreview)
                        {
                            return true;
                        }
                        NativeMethods.POINT clickPt = new NativeMethods.POINT();
                        clickPt.X = clickX;
                        clickPt.Y = clickY;
                        if (IsPointInWindowRect(hwnd, clickPt))
                        {
                            return true;
                        }
                    }
                }

                long switchTicks = InputLockGuard.LastUserWindowSwitchTicks;
                if (switchTicks > 0)
                {
                    long switchAgeMs = nowMs - switchTicks;
                    if (switchAgeMs >= 0 && switchAgeMs <= 800)
                    {
                        return true;
                    }
                }

                // Defensive fallback using current hardware key state
                bool lbtnDown = (NativeMethods.GetAsyncKeyState(NativeMethods.VK_LBUTTON) & 0x8000) != 0;
                if (lbtnDown)
                {
                    NativeMethods.POINT pt;
                    if (NativeMethods.GetCursorPos(out pt))
                    {
                        if (IsPointInWindowRect(hwnd, pt))
                        {
                            return true;
                        }
                        IntPtr trayHwnd = NativeMethods.FindWindowW("Shell_TrayWnd", null);
                        if (trayHwnd != IntPtr.Zero && IsPointInWindowRect(trayHwnd, pt))
                        {
                            return true;
                        }
                        IntPtr secTrayHwnd = NativeMethods.FindWindowW("Shell_SecondaryTrayWnd", null);
                        if (secTrayHwnd != IntPtr.Zero && IsPointInWindowRect(secTrayHwnd, pt))
                        {
                            return true;
                        }
                    }
                }
                bool altDown = (NativeMethods.GetAsyncKeyState(NativeMethods.VK_MENU) & 0x8000) != 0;
                bool tabDown = (NativeMethods.GetAsyncKeyState(NativeMethods.VK_TAB) & 0x8000) != 0;
                if (altDown && tabDown)
                {
                    return true;
                }
            }
            catch
            {
            }
            return false;
        }

        private void ExtendLaunchGuardExpiryLocked(long extensionMs)
        {
            if (!_launchGuardActive) return;
            long extended = DateTime.UtcNow.Ticks + extensionMs * TimeSpan.TicksPerMillisecond;
            if (_launchGuardHardCapUtcTicks > 0 && extended > _launchGuardHardCapUtcTicks)
            {
                extended = _launchGuardHardCapUtcTicks;
            }
            if (extended > _launchGuardExpiresUtcTicks)
            {
                _launchGuardExpiresUtcTicks = extended;
            }
        }

        private void OnWinEvent(
            IntPtr hWinEventHook,
            uint eventType,
            IntPtr hwnd,
            int idObject,
            int idChild,
            uint dwEventThread,
            uint dwmsEventTime)
        {
            if (_disposed != 0 || hwnd == IntPtr.Zero)
            {
                return;
            }

            if (eventType == NativeMethods.EVENT_OBJECT_SHOW)
            {
                // Fast-path: zero overhead when launch guard is inactive or event is not a top-level window show
                if (!_launchGuardActive || idObject != 0 || idChild != 0)
                {
                    return;
                }

                uint showGuardPid = 0;
                string showGuardProc = "";
                IntPtr showGuardUserFg = IntPtr.Zero;
                bool showCheck = false;
                bool showGuardExpired = false;

                lock (_watchLock)
                {
                    if (_launchGuardActive)
                    {
                        if (DateTime.UtcNow.Ticks > _launchGuardExpiresUtcTicks ||
                            _launchGuardUserFgHwnd == IntPtr.Zero ||
                            !NativeMethods.IsWindow(_launchGuardUserFgHwnd))
                        {
                            _launchGuardActive = false;
                            _launchGuardPid = 0;
                            _launchGuardProcBaseName = "";
                            _launchGuardUserFgHwnd = IntPtr.Zero;
                            _launchGuardExpiresUtcTicks = 0;
                            _launchGuardHardCapUtcTicks = 0;
                            showGuardExpired = true;
                        }
                        else if (hwnd != _launchGuardUserFgHwnd)
                        {
                            showCheck = true;
                            showGuardPid = _launchGuardPid;
                            showGuardProc = _launchGuardProcBaseName;
                            showGuardUserFg = _launchGuardUserFgHwnd;
                        }
                    }
                }

                if (showGuardExpired)
                {
                    InputLockGuard.SetPassiveMouseObserver(false);
                }

                if (showCheck && MatchesLaunchGuardWindow(hwnd, showGuardPid, showGuardProc))
                {
                    if (IsUserIntentionalActivation(hwnd))
                    {
                        ClearLaunchBackgroundGuard();
                        MarkUserPinnedForeground(hwnd);
                    }
                    else
                    {
                        NativeMethods.DemoteWindowToBottomAsync(hwnd);
                        if (showGuardUserFg != IntPtr.Zero &&
                            NativeMethods.GetForegroundWindow() == hwnd &&
                            NativeMethods.IsWindow(showGuardUserFg) &&
                            NativeMethods.IsWindowVisible(showGuardUserFg))
                        {
                            NativeMethods.RestoreForegroundWindowSafe(showGuardUserFg);
                        }
                    }
                }
                return;
            }

            if (eventType != NativeMethods.EVENT_SYSTEM_FOREGROUND)
            {
                return;
            }

            bool checkGuard = false;
            bool fgGuardExpired = false;
            uint guardPid = 0;
            string guardProc = "";
            IntPtr guardUserFg = IntPtr.Zero;

            lock (_watchLock)
            {
                if (_launchGuardActive)
                {
                    if (DateTime.UtcNow.Ticks > _launchGuardExpiresUtcTicks ||
                        _launchGuardUserFgHwnd == IntPtr.Zero ||
                        !NativeMethods.IsWindow(_launchGuardUserFgHwnd))
                    {
                        _launchGuardActive = false;
                        _launchGuardPid = 0;
                        _launchGuardProcBaseName = "";
                        _launchGuardUserFgHwnd = IntPtr.Zero;
                        _launchGuardExpiresUtcTicks = 0;
                        _launchGuardHardCapUtcTicks = 0;
                        fgGuardExpired = true;
                    }
                    else if (hwnd != _launchGuardUserFgHwnd)
                    {
                        checkGuard = true;
                        guardPid = _launchGuardPid;
                        guardProc = _launchGuardProcBaseName;
                        guardUserFg = _launchGuardUserFgHwnd;
                    }
                }
            }

            if (fgGuardExpired)
            {
                InputLockGuard.SetPassiveMouseObserver(false);
            }

            if (checkGuard)
            {
                if (MatchesLaunchGuardWindow(hwnd, guardPid, guardProc))
                {
                    bool userInitiated = IsUserIntentionalActivation(hwnd);
                    if (userInitiated)
                    {
                        ClearLaunchBackgroundGuard();
                        MarkUserPinnedForeground(hwnd);
                    }
                    else
                    {
                        lock (_watchLock)
                        {
                            ExtendLaunchGuardExpiryLocked(10000L);
                        }
                        NativeMethods.DemoteWindowToBottomAsync(hwnd);
                        if (guardUserFg != IntPtr.Zero && NativeMethods.IsWindow(guardUserFg) && NativeMethods.IsWindowVisible(guardUserFg))
                        {
                            NativeMethods.RestoreForegroundWindowSafe(guardUserFg);
                        }
                    }
                }
                else if (NativeMethods.IsWindow(hwnd) && NativeMethods.IsWindowVisible(hwnd) && !IsNonActivatingStopOverlayWindow(hwnd))
                {
                    // Fix C: track user's voluntary switch to another app W2 during cold start
                    lock (_watchLock)
                    {
                        if (_launchGuardActive)
                        {
                            _launchGuardUserFgHwnd = hwnd;
                        }
                    }
                }
            }

            // Pillar 2 auto-reset: if user switches to a different real window outside AI physical ops, clear pin
            IntPtr pinnedSnapshot = IntPtr.Zero;
            bool physExpectedSnapshot = false;
            lock (_watchLock)
            {
                pinnedSnapshot = _userPinnedHwnd;
                physExpectedSnapshot = _physicalExpected;
            }
            if (pinnedSnapshot != IntPtr.Zero &&
                !physExpectedSnapshot &&
                !InputLockGuard.IsPhysicalLockActive &&
                hwnd != IntPtr.Zero)
            {
                IntPtr evRoot = ResolveRootHwnd(hwnd);
                if (evRoot != IntPtr.Zero &&
                    evRoot != pinnedSnapshot &&
                    !IsSystemOrTransientWindow(evRoot) &&
                    !IsNonActivatingStopOverlayWindow(hwnd))
                {
                    lock (_watchLock)
                    {
                        if (_userPinnedHwnd == pinnedSnapshot && !_physicalExpected)
                        {
                            _userPinnedHwnd = IntPtr.Zero;
                            _userPinnedPid = 0;
                        }
                    }
                }
            }

            lock (_watchLock)
            {
                if (!_watching)
                {
                    return;
                }

                // Restoring or staying on user's original foreground window is never a steal
                if (hwnd == _initialForegroundHwnd)
                {
                    return;
                }

                // Defense-in-depth: ignore spurious EVENT_SYSTEM_FOREGROUND from our own
                // WS_EX_NOACTIVATE StopOverlay windows when user foreground was not actually stolen
                if (IsNonActivatingStopOverlayWindow(hwnd) && NativeMethods.GetForegroundWindow() != hwnd)
                {
                    return;
                }

                if (_physicalExpected)
                {
                    if (_allowedForegroundHwnd == IntPtr.Zero || hwnd == _allowedForegroundHwnd)
                    {
                        return;
                    }
                    IntPtr root = NativeMethods.GetAncestor(hwnd, NativeMethods.GA_ROOT);
                    if (root == _allowedForegroundHwnd)
                    {
                        return;
                    }
                    if (_allowedForegroundPid != 0)
                    {
                        uint evPid = 0;
                        NativeMethods.GetWindowThreadProcessId(hwnd, out evPid);
                        if (evPid == _allowedForegroundPid)
                        {
                            return;
                        }
                    }
                }
                else
                {
                    if (_allowedForegroundHwnd != IntPtr.Zero && hwnd == _allowedForegroundHwnd)
                    {
                        return;
                    }
                }

                _focusStealCount++;
                if (_focusStealEvents.Count < MAX_STEAL_EVENTS)
                {
                    _focusStealEvents.Add(BuildStealEvent(hwnd));
                }
            }
        }

        private static bool MatchesLaunchGuardWindow(IntPtr hwnd, uint guardPid, string guardProcBaseName)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            try
            {
                uint evPid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out evPid);
                if (evPid == 0) return false;
                if (guardPid != 0 && evPid == guardPid)
                {
                    return true;
                }
                if (guardPid != 0 && evPid != guardPid)
                {
                    uint curPid = evPid;
                    for (int depth = 0; depth < 3; depth++)
                    {
                        uint parentPid = NativeMethods.GetParentProcessId(curPid);
                        if (parentPid == 0 || parentPid == curPid)
                        {
                            break;
                        }
                        if (parentPid == guardPid)
                        {
                            return true;
                        }
                        curPid = parentPid;
                    }
                }
                if (!string.IsNullOrEmpty(guardProcBaseName))
                {
                    string procName = "";
                    string exePath = NativeMethods.QueryProcessExePath(evPid);
                    if (!string.IsNullOrEmpty(exePath))
                    {
                        procName = Path.GetFileNameWithoutExtension(exePath);
                    }
                    else
                    {
                        using (Process p = Process.GetProcessById((int)evPid))
                        {
                            procName = p.ProcessName ?? "";
                        }
                    }
                    if (!string.IsNullOrEmpty(procName) &&
                        string.Equals(procName, guardProcBaseName, StringComparison.OrdinalIgnoreCase))
                    {
                        return true;
                    }
                }
            }
            catch
            {
            }
            return false;
        }

        private const int WS_EX_NOACTIVATE_FLAG = 0x08000000;

        internal static bool IsNonActivatingStopOverlayWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return false;
            try
            {
                int exStyle = NativeMethods.GetWindowLongW(hwnd, NativeMethods.GWL_EXSTYLE);
                if ((exStyle & WS_EX_NOACTIVATE_FLAG) == 0)
                {
                    return false;
                }

                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                if (pid == 0) return false;

                string procName = "";
                string exePath = NativeMethods.QueryProcessExePath(pid);
                if (!string.IsNullOrEmpty(exePath))
                {
                    procName = Path.GetFileNameWithoutExtension(exePath);
                }
                else
                {
                    using (Process p = Process.GetProcessById((int)pid))
                    {
                        procName = p.ProcessName ?? "";
                    }
                }
                return string.Equals(procName, "StopOverlay", StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        private static FocusStealEvent BuildStealEvent(IntPtr hwnd)
        {
            FocusStealEvent ev = new FocusStealEvent();
            ev.Hwnd = "0x" + hwnd.ToInt64().ToString("X");

            string procName = "";
            try
            {
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                if (pid != 0)
                {
                    string exePath = NativeMethods.QueryProcessExePath(pid);
                    if (!string.IsNullOrEmpty(exePath))
                    {
                        procName = Path.GetFileNameWithoutExtension(exePath);
                    }
                    else
                    {
                        using (Process p = Process.GetProcessById((int)pid))
                        {
                            procName = p.ProcessName ?? "";
                        }
                    }
                }
            }
            catch
            {
            }

            string title = "";
            try
            {
                title = (NativeMethods.GetWindowTitle(hwnd) ?? "").Trim();
                if (title.Length > 80)
                {
                    title = title.Substring(0, 80);
                }
            }
            catch
            {
            }

            ev.Process = procName;
            ev.Title = title;
            return ev;
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref _disposed, 1) != 0)
            {
                return;
            }

            lock (_watchLock)
            {
                _watching = false;
                _launchGuardActive = false;
                _userPinnedHwnd = IntPtr.Zero;
                _userPinnedPid = 0;
            }
            InputLockGuard.SetPassiveMouseObserver(false);

            uint tid = _pumpThreadId;
            if (tid != 0)
            {
                try
                {
                    NativeMethods.PostThreadMessage(tid, NativeMethods.WM_QUIT, IntPtr.Zero, IntPtr.Zero);
                }
                catch
                {
                }
            }

            bool exited = true;
            if (_pumpThread != null && _pumpThread.IsAlive && Thread.CurrentThread != _pumpThread)
            {
                try
                {
                    exited = _pumpThread.Join(350);
                }
                catch
                {
                    exited = false;
                }
            }

            if (exited)
            {
                try { _readyEvent.Dispose(); } catch { }
                try { _flushDoneEvent.Dispose(); } catch { }
                if (_winEventDelegateHandle.IsAllocated)
                {
                    try { _winEventDelegateHandle.Free(); } catch { }
                }
            }
        }
    }

    internal sealed partial class WorkerEngine
    {
        // ====================================================================
        // Anti-Hallucination Telemetry & Window Metadata Helpers
        // ====================================================================
        private sealed class FocusTelemetryState
        {
            public IntPtr ForegroundHwnd;
            public string ForegroundSummary;
            public int TargetZOrder;
            public bool FocusStolenForced;
            public string Reason;
        }

        private static string SanitizePipe(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            return s.Replace('|', '\u00A6').Replace("\r\n", " ").Replace('\r', ' ').Replace('\n', ' ');
        }

        private static string ShortProcName(string procName)
        {
            string clean = SanitizePipe(procName).Trim();
            if (clean.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            {
                clean = clean.Substring(0, clean.Length - 4);
            }
            return clean;
        }

        private static string TruncateTitle(string title, int maxLen)
        {
            string clean = SanitizePipe(title).Trim();
            if (clean.Length <= maxLen) return clean;
            return clean.Substring(0, maxLen);
        }

        private FocusTelemetryState CaptureTelemetryState(IntPtr targetWindowHwnd)
        {
            FocusTelemetryState st = new FocusTelemetryState();
            IntPtr fg = NativeMethods.GetForegroundWindow();
            st.ForegroundHwnd = fg;
            st.ForegroundSummary = BuildWindowBriefString(fg);
            st.TargetZOrder = GetWindowZOrderRank(targetWindowHwnd);
            return st;
        }

        internal IntPtr FindBlockingModalDialog(IntPtr targetHwnd)
        {
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return IntPtr.Zero;
            }
            uint targetPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetHwnd, out targetPid);
            if (targetPid == 0)
            {
                return IntPtr.Zero;
            }

            bool targetDisabled = !NativeMethods.IsWindowEnabled(targetHwnd);
            IntPtr ownedMatch = IntPtr.Zero;
            IntPtr dialogMatch = IntPtr.Zero;
            IntPtr enabledSamePidMatch = IntPtr.Zero;
            List<IntPtr> winUiPopupCandidates = new List<IntPtr>();

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (hWnd == targetHwnd) return true;
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd)) return true;

                uint winPid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out winPid);
                if (winPid != targetPid) return true;

                string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                if (string.Equals(cls, "IME", StringComparison.Ordinal) ||
                    string.Equals(cls, "MSCTFIME UI", StringComparison.Ordinal) ||
                    string.Equals(cls, "tooltips_class32", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(cls, "SysShadow", StringComparison.OrdinalIgnoreCase) ||
                    IsTransientNonModalMenuClass(cls))
                {
                    return true;
                }

                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc) || (rc.Right - rc.Left) <= 2 || (rc.Bottom - rc.Top) <= 2)
                {
                    return true;
                }

                IntPtr owner = NativeMethods.GetWindow(hWnd, NativeMethods.GW_OWNER);
                if (owner == targetHwnd)
                {
                    if (IsWinUiWindowedPopupClass(cls) && !targetDisabled)
                    {
                        if (winUiPopupCandidates.Count < 4)
                        {
                            winUiPopupCandidates.Add(hWnd);
                        }
                        return true;
                    }
                    ownedMatch = hWnd;
                    return false;
                }

                if (dialogMatch == IntPtr.Zero &&
                    string.Equals(cls, "#32770", StringComparison.Ordinal) &&
                    (targetDisabled || NativeMethods.IsWindowEnabled(hWnd)))
                {
                    dialogMatch = hWnd;
                }

                if (IsWinUiWindowedPopupClass(cls) && (targetDisabled || NativeMethods.IsWindowEnabled(hWnd)))
                {
                    if (targetDisabled)
                    {
                        if (dialogMatch == IntPtr.Zero)
                        {
                            dialogMatch = hWnd;
                        }
                    }
                    else if (winUiPopupCandidates.Count < 4)
                    {
                        winUiPopupCandidates.Add(hWnd);
                    }
                }

                if (targetDisabled && enabledSamePidMatch == IntPtr.Zero && NativeMethods.IsWindowEnabled(hWnd))
                {
                    enabledSamePidMatch = hWnd;
                }

                return true;
            });

            if (ownedMatch != IntPtr.Zero) return ownedMatch;
            if (dialogMatch != IntPtr.Zero) return dialogMatch;
            for (int i = 0; i < winUiPopupCandidates.Count; i++)
            {
                if (PopupHasModalDecisionButton(winUiPopupCandidates[i], 6))
                {
                    return winUiPopupCandidates[i];
                }
            }
            return enabledSamePidMatch;
        }

        internal void AttachBlockingModalWarning(Dictionary<string, object> response, IntPtr targetHwnd)
        {
            if (response == null || targetHwnd == IntPtr.Zero) return;
            if (response.ContainsKey("blocking_dialog"))
            {
                return;
            }
            IntPtr blockingModal;
            IntPtr inWinDlgEl;
            List<IntPtr> preBtns;
            if (!DetectBlockingModalDialog(targetHwnd, false, out blockingModal, out inWinDlgEl, out preBtns))
            {
                return;
            }
            try
            {
                string modalHwndStr = FormatHwnd(blockingModal);
                string modalTitle = (NativeMethods.GetWindowTitle(blockingModal) ?? "").Trim();
                string modalClass = (NativeMethods.GetWindowClass(blockingModal) ?? "").Trim();

                Dictionary<string, object> modalInfo = new Dictionary<string, object>();
                modalInfo["hwnd"] = modalHwndStr;
                if (modalTitle.Length > 0) modalInfo["title"] = modalTitle;
                if (modalClass.Length > 0) modalInfo["class_name"] = modalClass;
                response["blocking_modal"] = modalInfo;

                if (!response.ContainsKey("blocking_dialog"))
                {
                    Dictionary<string, object> dlgPayload = BuildBlockingDialogPayload(blockingModal, inWinDlgEl, preBtns);
                    if (dlgPayload != null)
                    {
                        response["blocking_dialog"] = dlgPayload;
                    }
                }
                response["hint"] = "ATTENZIONE: dialog modale bloccante attiva (" + modalHwndStr + (modalTitle.Length > 0 ? " | " + modalTitle : "") + "): usa i ref_id in blocking_dialog.buttons o chiama cu_inspect(mode:'snapshot', hwnd='" + modalHwndStr + "').";
            }
            finally
            {
                ReleaseElementList(preBtns);
                UiaCom.SafeRelease(ref inWinDlgEl);
            }
        }

        private void AttachAntiHallucinationTelemetry(
            Dictionary<string, object> response,
            string methodUsed,
            long durationMs,
            IntPtr targetWindowHwnd,
            FocusTelemetryState before)
        {
            FocusTelemetryState after = CaptureTelemetryState(targetWindowHwnd);
            if (targetWindowHwnd != IntPtr.Zero &&
                before != null &&
                before.TargetZOrder >= 0 &&
                after.TargetZOrder == -1)
            {
                Thread.Sleep(220);
                after = CaptureTelemetryState(targetWindowHwnd);
            }
            bool windowClosedFlag = response != null &&
                                    response.ContainsKey("window_closed") &&
                                    response["window_closed"] is bool &&
                                    (bool)response["window_closed"];
            string resAction = (response != null && response.ContainsKey("action") && response["action"] != null)
                ? response["action"].ToString().Trim().ToLowerInvariant()
                : "";
            bool isLaunchAppAction = string.Equals(resAction, "launch_app", StringComparison.Ordinal);
            bool targetClosedWithoutForcedSteal =
                !isLaunchAppAction &&
                (before == null || !before.FocusStolenForced) &&
                (windowClosedFlag || (targetWindowHwnd != IntPtr.Zero && !NativeMethods.IsWindow(targetWindowHwnd)));

            bool focusStolen = (before != null && before.FocusStolenForced) ||
                               (!targetClosedWithoutForcedSteal && before != null && before.ForegroundHwnd != after.ForegroundHwnd);

            if (!string.IsNullOrEmpty(methodUsed))
            {
                response["method_used"] = methodUsed;
            }
            response["duration_ms"] = durationMs;
            response["focus_stolen"] = focusStolen;
            response["foreground_before"] = before.ForegroundSummary;
            response["foreground_after"] = after.ForegroundSummary;
            response["target_z_order_before"] = before.TargetZOrder;
            response["target_z_order_after"] = after.TargetZOrder;
            response["auto_set_focus"] = _hasUia2 ? UiaCom.GetAutoSetFocus(_uia2) : -1;
            if (before != null && !string.IsNullOrEmpty(before.Reason) && !response.ContainsKey("reason"))
            {
                response["reason"] = before.Reason;
            }
            else if (focusStolen && !response.ContainsKey("reason"))
            {
                response["reason"] = "UIA_PATTERN_UNAVAILABLE";
            }
        }

        private string BuildWindowBriefString(IntPtr hwnd)
        {
            string hwndStr = FormatHwnd(hwnd);
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd))
            {
                return hwndStr + "||";
            }
            uint pid = 0;
            NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
            string exePath = NativeMethods.QueryProcessExePath(pid);
            string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
            string shortProc = ShortProcName(procName);
            string shortTitle = TruncateTitle(NativeMethods.GetWindowTitle(hwnd), 40);
            return hwndStr + "|" + shortProc + "|" + shortTitle;
        }

        private static void EnumInteractiveWindows(NativeMethods.EnumWindowsProc enumCb)
        {
            List<Dictionary<string, object>> dummyErrors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> dummyDiag = new List<Dictionary<string, object>>();
            using (InteractiveDesktopScope desk = new InteractiveDesktopScope(dummyErrors, dummyDiag, false))
            {
                bool invoked = false;
                NativeMethods.EnumWindowsProc wrappedCb = delegate(IntPtr hWnd, IntPtr lParam)
                {
                    invoked = true;
                    return enumCb(hWnd, lParam);
                };
                if (desk.DesktopHandle != IntPtr.Zero)
                {
                    NativeMethods.EnumDesktopWindows(desk.DesktopHandle, wrappedCb, IntPtr.Zero);
                }
                if (!invoked)
                {
                    NativeMethods.EnumWindows(enumCb, IntPtr.Zero);
                }
            }
        }

        private int GetWindowZOrderRank(IntPtr targetHwnd)
        {
            if (targetHwnd == IntPtr.Zero) return -1;
            int rank = 0;
            int foundRank = -1;
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                bool isMin = NativeMethods.IsIconic(hWnd);
                string clsName = NativeMethods.GetWindowClass(hWnd);
                bool isUwpCoreWin = string.Equals(clsName, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase);
                if (!NativeMethods.IsWindowVisible(hWnd) || (!isMin && !isUwpCoreWin && NativeMethods.IsWindowCloaked(hWnd)))
                {
                    return true;
                }
                rank++;
                if (hWnd == targetHwnd)
                {
                    foundRank = rank;
                    return false;
                }
                return true;
            });
            return foundRank;
        }

        private static bool ContainsAnyToken(string haystackLower, string[] tokens)
        {
            if (string.IsNullOrEmpty(haystackLower)) return false;
            for (int i = 0; i < tokens.Length; i++)
            {
                if (haystackLower.IndexOf(tokens[i], StringComparison.Ordinal) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private static string ClassifyAppCategory(string processName, string exePath, string title, string className)
        {
            if (string.Equals(className, "#32770", StringComparison.Ordinal))
            {
                return "file_dialog";
            }
            string p = (processName ?? "").ToLowerInvariant();
            if (ContainsAnyToken(p, BrowserProcessTokens)) return "browser";
            if (ContainsAnyToken(p, PdfViewerTokens)) return "pdf_viewer";
            if (ContainsAnyToken(p, EditorTokens)) return "editor";
            if (ContainsAnyToken(p, OfficeTokens)) return "office";
            if (ContainsAnyToken(p, CommTokens)) return "communication";
            if (p.IndexOf("explorer", StringComparison.Ordinal) >= 0) return "file_manager";
            return "other";
        }

        private static bool IsAntigravityProcess(string processName, string exePath)
        {
            string p = (processName ?? "").Trim();
            if (string.Equals(p, "Antigravity.exe", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(p, "Antigravity", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            if (!string.IsNullOrEmpty(exePath))
            {
                string fname = Path.GetFileName(exePath);
                if (string.Equals(fname, "Antigravity.exe", StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            return false;
        }

        private static bool IsWindowAntigravity(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return false;
            uint pid = 0;
            NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
            string exePath = NativeMethods.QueryProcessExePath(pid);
            string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
            return IsAntigravityProcess(procName, exePath);
        }

        private static List<Dictionary<string, object>> EnumerateMonitors(List<Dictionary<string, object>> errors)
        {
            List<Dictionary<string, object>> monitors = new List<Dictionary<string, object>>();

            NativeMethods.MonitorEnumProc cb = delegate(IntPtr hMonitor, IntPtr hdc, IntPtr lprcMonitor, IntPtr dwData)
            {
                NativeMethods.MONITORINFOEXW mi = new NativeMethods.MONITORINFOEXW();
                mi.cbSize = Marshal.SizeOf(typeof(NativeMethods.MONITORINFOEXW));
                if (!NativeMethods.GetMonitorInfoW(hMonitor, ref mi))
                {
                    int err = Marshal.GetLastWin32Error();
                    if (errors != null)
                    {
                        Dictionary<string, object> e = new Dictionary<string, object>();
                        e["source"] = "GetMonitorInfoW";
                        e["error_code"] = err;
                        e["message"] = string.Format(CultureInfo.InvariantCulture, "GetMonitorInfoW failed for monitor {0} (Win32 error {1})", hMonitor.ToInt64(), err);
                        errors.Add(e);
                    }
                    return true;
                }

                uint dpiX = 96;
                uint dpiY = 96;
                try
                {
                    int hr = NativeMethods.GetDpiForMonitor(hMonitor, NativeMethods.MDT_EFFECTIVE_DPI, out dpiX, out dpiY);
                    if (hr != 0)
                    {
                        try
                        {
                            uint sysDpi = NativeMethods.GetDpiForSystem();
                            if (sysDpi > 0) dpiX = sysDpi;
                        }
                        catch
                        {
                        }
                    }
                }
                catch (Exception ex)
                {
                    if (errors != null)
                    {
                        Dictionary<string, object> e = new Dictionary<string, object>();
                        e["source"] = "GetDpiForMonitor";
                        e["device"] = mi.szDevice ?? "";
                        e["message"] = ex.Message;
                        errors.Add(e);
                    }
                }

                int valDpi = dpiX > 0 ? (int)dpiX : 96;
                int scalingPct = (int)Math.Round((valDpi / 96.0) * 100.0);
                double scaleFactor = scalingPct / 100.0;

                NativeMethods.RECT rc = mi.rcMonitor;
                NativeMethods.RECT rcWork = mi.rcWork;
                int physW = rc.Right - rc.Left;
                int physH = rc.Bottom - rc.Top;
                int logW = scaleFactor > 0 ? (int)Math.Round(physW / scaleFactor) : physW;
                int logH = scaleFactor > 0 ? (int)Math.Round(physH / scaleFactor) : physH;

                Dictionary<string, object> physRect = BuildRectDict(rc.Left, rc.Top, rc.Right, rc.Bottom);
                Dictionary<string, object> workRect = BuildRectDict(rcWork.Left, rcWork.Top, rcWork.Right, rcWork.Bottom);
                Dictionary<string, object> logRect = BuildRectDict(rc.Left, rc.Top, rc.Left + logW, rc.Top + logH);

                Dictionary<string, object> m = new Dictionary<string, object>();
                m["h_monitor"] = hMonitor.ToInt64();
                m["hmonitor"] = hMonitor.ToInt64();
                m["device"] = mi.szDevice ?? "";
                m["device_name"] = mi.szDevice ?? "";
                m["is_primary"] = (mi.dwFlags & 1) != 0;
                m["dpi"] = valDpi;
                m["scaling_pct"] = scalingPct;
                m["rc_monitor"] = physRect;
                m["rc_work"] = workRect;
                m["physical_rect"] = physRect;
                m["work_area_rect"] = workRect;
                m["logical_rect"] = logRect;
                monitors.Add(m);
                return true;
            };

            if (!NativeMethods.EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, cb, IntPtr.Zero))
            {
                int err = Marshal.GetLastWin32Error();
                if (errors != null)
                {
                    Dictionary<string, object> e = new Dictionary<string, object>();
                    e["source"] = "EnumDisplayMonitors";
                    e["error_code"] = err;
                    e["message"] = string.Format(CultureInfo.InvariantCulture, "EnumDisplayMonitors failed (Win32 error {0})", err);
                    errors.Add(e);
                }
            }

            monitors.Sort(delegate(Dictionary<string, object> a, Dictionary<string, object> b)
            {
                bool aPrim = (bool)a["is_primary"];
                bool bPrim = (bool)b["is_primary"];
                if (aPrim != bPrim) return aPrim ? -1 : 1;
                Dictionary<string, object> ra = (Dictionary<string, object>)a["rc_monitor"];
                Dictionary<string, object> rb = (Dictionary<string, object>)b["rc_monitor"];
                int leftCmp = ((int)ra["left"]).CompareTo((int)rb["left"]);
                if (leftCmp != 0) return leftCmp;
                return ((int)ra["top"]).CompareTo((int)rb["top"]);
            });

            for (int i = 0; i < monitors.Count; i++)
            {
                monitors[i]["monitor_index"] = i + 1;
                monitors[i]["index"] = i + 1;
            }
            return monitors;
        }

        private static int GetMonitorIndexForWindow(IntPtr hwnd, List<Dictionary<string, object>> monitors)
        {
            if (monitors == null || monitors.Count == 0) return 0;
            IntPtr hMon = NativeMethods.MonitorFromWindow(hwnd, NativeMethods.MONITOR_DEFAULTTONEAREST);
            long hVal = hMon.ToInt64();
            for (int i = 0; i < monitors.Count; i++)
            {
                if ((long)monitors[i]["h_monitor"] == hVal)
                {
                    return (int)monitors[i]["monitor_index"];
                }
            }
            return 1;
        }

        private static Dictionary<string, object> BuildRectDict(int left, int top, int right, int bottom)
        {
            Dictionary<string, object> r = new Dictionary<string, object>();
            r["left"] = left;
            r["top"] = top;
            r["right"] = right;
            r["bottom"] = bottom;
            r["width"] = right - left;
            r["height"] = bottom - top;
            return r;
        }

        private Dictionary<string, object> BuildDetailedWindowInfo(
            IntPtr hWnd,
            IntPtr fgHwnd,
            List<Dictionary<string, object>> monitors,
            List<Dictionary<string, object>> errors,
            HashSet<uint> loggedPidErrors,
            HashSet<long> loggedDwmErrors)
        {
            string title = NativeMethods.GetWindowTitle(hWnd).Trim();
            string className = NativeMethods.GetWindowClass(hWnd);

            NativeMethods.RECT rc;
            if (!NativeMethods.GetWindowRect(hWnd, out rc))
            {
                int err = Marshal.GetLastWin32Error();
                if (errors != null)
                {
                    Dictionary<string, object> e = new Dictionary<string, object>();
                    e["source"] = "GetWindowRect";
                    e["hwnd"] = FormatHwnd(hWnd);
                    e["error_code"] = err;
                    e["message"] = string.Format(CultureInfo.InvariantCulture, "GetWindowRect failed for HWND {0} (Win32 error {1})", FormatHwnd(hWnd), err);
                    errors.Add(e);
                }
            }

            uint pid = 0;
            NativeMethods.GetWindowThreadProcessId(hWnd, out pid);
            string exePath = NativeMethods.QueryProcessExePath(pid);
            string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);

            int cloaked = 0;
            int hrDwm = NativeMethods.DwmGetWindowAttribute(hWnd, NativeMethods.DWMWA_CLOAKED, out cloaked, sizeof(int));
            if (hrDwm != 0 && errors != null && loggedDwmErrors != null && !loggedDwmErrors.Contains(hWnd.ToInt64()))
            {
                loggedDwmErrors.Add(hWnd.ToInt64());
                Dictionary<string, object> e = new Dictionary<string, object>();
                e["source"] = "DwmGetWindowAttribute(DWMWA_CLOAKED)";
                e["hwnd"] = FormatHwnd(hWnd);
                e["hresult"] = "0x" + hrDwm.ToString("X8", CultureInfo.InvariantCulture);
                e["message"] = string.Format(CultureInfo.InvariantCulture, "DwmGetWindowAttribute failed for HWND {0} (HRESULT 0x{1:X8})", FormatHwnd(hWnd), hrDwm);
                errors.Add(e);
            }
            bool isCloaked = (hrDwm == 0 && cloaked != 0);

            bool isMin = NativeMethods.IsIconic(hWnd);
            bool isMax = NativeMethods.IsZoomed(hWnd);
            string winState = isMin ? "minimized" : (isMax ? "maximized" : "normal");
            bool isAntigravity = IsAntigravityProcess(procName, exePath);
            bool isDialog = string.Equals(className, "#32770", StringComparison.Ordinal);
            string category = ClassifyAppCategory(procName, exePath, title, className);

            Dictionary<string, object> item = new Dictionary<string, object>();
            item["hwnd"] = FormatHwnd(hWnd);
            item["hwnd_int"] = hWnd.ToInt64();
            item["pid"] = (int)pid;
            item["process_name"] = procName;
            item["exe_path"] = exePath;
            item["title"] = title;
            item["class_name"] = className;
            item["category"] = category;
            item["is_minimized"] = isMin;
            item["window_state"] = winState;
            item["state"] = winState;
            item["is_cloaked"] = isCloaked;
            item["is_antigravity"] = isAntigravity;
            item["is_dialog"] = isDialog;
            item["is_foreground"] = (fgHwnd != IntPtr.Zero && hWnd == fgHwnd);
            item["monitor_index"] = GetMonitorIndexForWindow(hWnd, monitors);
            item["rect"] = BuildRectDict(rc.Left, rc.Top, rc.Right, rc.Bottom);
            item["bounds"] = BuildBoundsDict(rc);
            item["visible_pct"] = 0.0;
            item["occluded_by"] = new List<Dictionary<string, object>>();
            item["occluded_by_topmost"] = null;
            return item;
        }

        private static void ComputeWindowOcclusions(List<Dictionary<string, object>> zWindows)
        {
            List<Dictionary<string, object>> activeAbove = new List<Dictionary<string, object>>();

            for (int i = 0; i < zWindows.Count; i++)
            {
                Dictionary<string, object> win = zWindows[i];
                Dictionary<string, object> r = (Dictionary<string, object>)win["rect"];
                int wl = (int)r["left"];
                int wt = (int)r["top"];
                int wr = (int)r["right"];
                int wb = (int)r["bottom"];
                int winW = Math.Max(0, (int)r["width"]);
                int winH = Math.Max(0, (int)r["height"]);
                long winArea = (long)winW * (long)winH;

                bool isCloaked = (bool)win["is_cloaked"];
                string state = win["state"].ToString();
                if (isCloaked || state == "minimized" || winArea <= 0)
                {
                    win["visible_pct"] = 0.0;
                    win["occluded_by"] = new List<Dictionary<string, object>>();
                    win["occluded_by_topmost"] = null;
                    continue;
                }

                List<NativeMethods.RECT> occludingRects = new List<NativeMethods.RECT>();
                List<Dictionary<string, object>> occludedBy = new List<Dictionary<string, object>>();

                for (int j = 0; j < activeAbove.Count; j++)
                {
                    Dictionary<string, object> upper = activeAbove[j];
                    Dictionary<string, object> ur = (Dictionary<string, object>)upper["rect"];
                    int ix1 = Math.Max(wl, (int)ur["left"]);
                    int iy1 = Math.Max(wt, (int)ur["top"]);
                    int ix2 = Math.Min(wr, (int)ur["right"]);
                    int iy2 = Math.Min(wb, (int)ur["bottom"]);
                    if (ix2 > ix1 && iy2 > iy1)
                    {
                        NativeMethods.RECT oRc = new NativeMethods.RECT();
                        oRc.Left = ix1;
                        oRc.Top = iy1;
                        oRc.Right = ix2;
                        oRc.Bottom = iy2;
                        occludingRects.Add(oRc);

                        long interArea = (long)(ix2 - ix1) * (long)(iy2 - iy1);
                        Dictionary<string, object> occ = new Dictionary<string, object>();
                        occ["hwnd"] = upper["hwnd"];
                        occ["z_index"] = upper["z_index"];
                        occ["process_name"] = upper["process_name"];
                        occ["title"] = upper["title"];
                        occ["overlap_pct"] = Math.Round((interArea / (double)winArea) * 100.0, 1);
                        occludedBy.Add(occ);
                    }
                }

                double visiblePct;
                if (occludingRects.Count == 0)
                {
                    visiblePct = 100.0;
                }
                else
                {
                    HashSet<int> xSet = new HashSet<int>();
                    HashSet<int> ySet = new HashSet<int>();
                    xSet.Add(wl);
                    xSet.Add(wr);
                    ySet.Add(wt);
                    ySet.Add(wb);
                    for (int k = 0; k < occludingRects.Count; k++)
                    {
                        xSet.Add(occludingRects[k].Left);
                        xSet.Add(occludingRects[k].Right);
                        ySet.Add(occludingRects[k].Top);
                        ySet.Add(occludingRects[k].Bottom);
                    }
                    List<int> xs = new List<int>(xSet);
                    List<int> ys = new List<int>(ySet);
                    xs.Sort();
                    ys.Sort();

                    double coveredArea = 0.0;
                    for (int xi = 0; xi < xs.Count - 1; xi++)
                    {
                        int dx = xs[xi + 1] - xs[xi];
                        if (dx <= 0) continue;
                        double cx = (xs[xi] + xs[xi + 1]) * 0.5;
                        for (int yj = 0; yj < ys.Count - 1; yj++)
                        {
                            int dy = ys[yj + 1] - ys[yj];
                            if (dy <= 0) continue;
                            double cy = (ys[yj] + ys[yj + 1]) * 0.5;
                            for (int k = 0; k < occludingRects.Count; k++)
                            {
                                NativeMethods.RECT oRc = occludingRects[k];
                                if (oRc.Left <= cx && cx <= oRc.Right && oRc.Top <= cy && cy <= oRc.Bottom)
                                {
                                    coveredArea += (double)dx * (double)dy;
                                    break;
                                }
                            }
                        }
                    }
                    double rawVis = ((winArea - coveredArea) / (double)winArea) * 100.0;
                    if (rawVis < 0.0) rawVis = 0.0;
                    if (rawVis > 100.0) rawVis = 100.0;
                    visiblePct = Math.Round(rawVis, 1);
                }

                win["visible_pct"] = visiblePct;
                win["occluded_by"] = occludedBy;
                win["occluded_by_topmost"] = occludedBy.Count > 0 ? occludedBy[0] : null;
                activeAbove.Add(win);
            }
        }

        private bool EnsureWindowUnminimized(IntPtr targetHwnd, Dictionary<string, object> p)
        {
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return false;
            }
            if (IsShellWindow(targetHwnd) || IsTransientMenuOrPopupWindow(targetHwnd))
            {
                return false;
            }
            if (!NativeMethods.IsIconic(targetHwnd))
            {
                return false;
            }
            bool autoRestore = GetBoolParam(p, "auto_restore_minimized", true);
            if (!autoRestore)
            {
                return false;
            }

            IntPtr fgBefore = NativeMethods.GetForegroundWindow();

            NativeMethods.ShowWindowAsync(targetHwnd, NativeMethods.SW_SHOWNOACTIVATE);
            NativeMethods.SetWindowPos(
                targetHwnd,
                NativeMethods.HWND_BOTTOM,
                0,
                0,
                0,
                0,
                NativeMethods.SWP_NOSIZE | NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOACTIVATE);
            Thread.Sleep(120);

            int waitCount = 0;
            while (NativeMethods.IsIconic(targetHwnd) && waitCount < 5)
            {
                Thread.Sleep(30);
                waitCount++;
            }

            NativeMethods.SetWindowPos(
                targetHwnd,
                NativeMethods.HWND_BOTTOM,
                0,
                0,
                0,
                0,
                NativeMethods.SWP_NOSIZE | NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOACTIVATE);

            IntPtr fgAfter = NativeMethods.GetForegroundWindow();
            if (fgBefore != IntPtr.Zero && fgBefore != targetHwnd && fgAfter != fgBefore && NativeMethods.IsWindow(fgBefore))
            {
                uint dummyPid = 0;
                uint fgTid = fgAfter != IntPtr.Zero ? NativeMethods.GetWindowThreadProcessId(fgAfter, out dummyPid) : 0;
                uint prevTid = NativeMethods.GetWindowThreadProcessId(fgBefore, out dummyPid);
                uint curTid = NativeMethods.GetCurrentThreadId();
                if (fgTid != 0 && fgTid != curTid)
                {
                    NativeMethods.AttachThreadInput(curTid, fgTid, true);
                }
                if (prevTid != 0 && prevTid != curTid)
                {
                    NativeMethods.AttachThreadInput(curTid, prevTid, true);
                }
                NativeMethods.SetForegroundWindow(fgBefore);
                if (prevTid != 0 && prevTid != curTid)
                {
                    NativeMethods.AttachThreadInput(curTid, prevTid, false);
                }
                if (fgTid != 0 && fgTid != curTid)
                {
                    NativeMethods.AttachThreadInput(curTid, fgTid, false);
                }
            }

            return true;
        }



        // ====================================================================
        // 9. cu_status / bg_status & Self-Service Doctor Diagnostics
        // ====================================================================
        private Dictionary<string, object> BuildDoctorReport(string overlayExe)
        {
            Dictionary<string, object> doc = new Dictionary<string, object>();
            List<string> warnings = new List<string>();

            // 1. Privilege level (standard vs admin)
            bool isAdmin = false;
            try
            {
                using (System.Security.Principal.WindowsIdentity id = System.Security.Principal.WindowsIdentity.GetCurrent())
                {
                    System.Security.Principal.WindowsPrincipal wp = new System.Security.Principal.WindowsPrincipal(id);
                    isAdmin = wp.IsInRole(System.Security.Principal.WindowsBuiltInRole.Administrator);
                }
            }
            catch
            {
                isAdmin = false;
            }
            doc["privilege_level"] = isAdmin ? "admin" : "standard";

            // 2. DPI awareness
            string dpiLevel = !string.IsNullOrEmpty(Program.DpiAwarenessLevel) ? Program.DpiAwarenessLevel : "unknown";
            doc["dpi_awareness"] = dpiLevel;
            if (!string.Equals(dpiLevel, "per_monitor_v2", StringComparison.OrdinalIgnoreCase))
            {
                warnings.Add("DPI awareness non ottimale (" + dpiLevel + "); atteso per_monitor_v2.");
            }

            // 3. UIA2 AutoSetFocus
            int autoFocus = _hasUia2 ? UiaCom.GetAutoSetFocus(_uia2) : -1;
            doc["uia2_autosetfocus"] = autoFocus;
            if (autoFocus != 0)
            {
                warnings.Add("IUIAutomation2 AutoSetFocus != 0 (" + autoFocus.ToString(CultureInfo.InvariantCulture) + ").");
            }

            // 4. UIA CacheRequest probe
            string cacheReqStatus = "unavailable";
            try
            {
                IntPtr testCache = UiaCom.CreateSnapshotCacheRequest(_uia2);
                if (testCache != IntPtr.Zero)
                {
                    cacheReqStatus = "ok";
                    UiaCom.SafeRelease(ref testCache);
                }
            }
            catch
            {
                cacheReqStatus = "unavailable";
            }
            doc["uia_cache_request"] = cacheReqStatus;
            if (cacheReqStatus != "ok")
            {
                warnings.Add("UIA CacheRequest non disponibile; snapshot in modalita live fallback.");
            }

            // 5. Windows Synthetic Pointer L1.5 probe
            string synthStatus = (EnsureSyntheticPointerDevice(false) != IntPtr.Zero) ? "ok" : "unavailable";
            doc["synthetic_pointer"] = synthStatus;

            // 6. StopOverlay status
            string overlayStatus = "missing";
            Process[] ovProcs = null;
            try
            {
                ovProcs = Process.GetProcessesByName("StopOverlay");
                if (ovProcs != null && ovProcs.Length > 0)
                {
                    overlayStatus = "running";
                }
                else if (!string.IsNullOrEmpty(overlayExe) && File.Exists(overlayExe))
                {
                    overlayStatus = "ready";
                }
            }
            catch
            {
                overlayStatus = (!string.IsNullOrEmpty(overlayExe) && File.Exists(overlayExe)) ? "ready" : "missing";
            }
            finally
            {
                if (ovProcs != null)
                {
                    for (int i = 0; i < ovProcs.Length; i++)
                    {
                        try { if (ovProcs[i] != null) ovProcs[i].Dispose(); } catch { }
                    }
                }
            }
            doc["stop_overlay"] = overlayStatus;
            if (overlayStatus == "missing")
            {
                warnings.Add("StopOverlay.exe non trovato; eseguire build.ps1.");
            }

            // 7. UIPI elevated visible windows check (only relevant when worker is standard user)
            List<string> elevatedApps = new List<string>();
            if (!isAdmin)
            {
                HashSet<string> seenApps = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                try
                {
                    EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                    {
                        if (elevatedApps.Count >= 5) return false;
                        if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsIconic(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                        {
                            return true;
                        }
                        uint pid = 0;
                        NativeMethods.GetWindowThreadProcessId(hWnd, out pid);
                        if (pid == 0) return true;
                        bool accessDenied;
                        bool procElev = NativeMethods.IsProcessElevated(pid, out accessDenied);
                        if (procElev || accessDenied)
                        {
                            string pName = GetProcessNameSafe((int)pid);
                            if (string.IsNullOrEmpty(pName)) pName = "pid:" + pid.ToString(CultureInfo.InvariantCulture);
                            if (!string.Equals(pName, "Antigravity", StringComparison.OrdinalIgnoreCase) &&
                                !string.Equals(pName, "TextInputHost", StringComparison.OrdinalIgnoreCase) &&
                                seenApps.Add(pName))
                            {
                                elevatedApps.Add(pName);
                            }
                        }
                        return true;
                    });
                }
                catch
                {
                }
            }
            doc["uipi_elevated_windows"] = elevatedApps;
            if (elevatedApps.Count > 0)
            {
                warnings.Add("Finestre elevate (UIPI) non pilotabili da worker standard: " + string.Join(", ", elevatedApps.ToArray()));
            }

            // 8. Stale cache binaries check
            int staleCacheCount = 0;
            try
            {
                string selfExe = Process.GetCurrentProcess().MainModule != null
                    ? Process.GetCurrentProcess().MainModule.FileName
                    : "";
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                if (!string.IsNullOrEmpty(baseDir) && Directory.Exists(baseDir))
                {
                    string[] cachedFiles = Directory.GetFiles(baseDir, "ComputerUseWorker_*.exe");
                    for (int i = 0; i < cachedFiles.Length; i++)
                    {
                        if (string.IsNullOrEmpty(selfExe) ||
                            !string.Equals(Path.GetFullPath(cachedFiles[i]), Path.GetFullPath(selfExe), StringComparison.OrdinalIgnoreCase))
                        {
                            staleCacheCount++;
                        }
                    }
                }
            }
            catch
            {
            }
            doc["stale_cache_binaries"] = staleCacheCount;
            if (staleCacheCount > 0)
            {
                warnings.Add("Trovati " + staleCacheCount.ToString(CultureInfo.InvariantCulture) + " binari obsoleti in bin/cache/.");
            }

            doc["health"] = warnings.Count == 0 ? "ok" : "warn";
            if (warnings.Count > 0)
            {
                doc["warnings"] = warnings;
            }
            return doc;
        }

        private Dictionary<string, object> HandleStatus()
        {
            EnsureZeroFocusMode();
            List<Dictionary<string, object>> monErrors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> monitors = EnumerateMonitors(monErrors);

            string overlayExe = FindStopOverlayExecutable();
            Dictionary<string, object> doctor = BuildDoctorReport(overlayExe);
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["worker_alive"] = true;
            res["worker_pid"] = Process.GetCurrentProcess().Id;
            res["tools_count"] = 6;
            res["modules_count"] = 19;
            res["dpi_mode"] = _dpiModeLabel;
            res["dpi_awareness"] = Program.DpiAwarenessLevel;
            res["monitors_count"] = monitors.Count;
            res["uia2_active"] = _hasUia2;
            res["auto_set_focus"] = _hasUia2 ? UiaCom.GetAutoSetFocus(_uia2) : -1;
            res["panic_hook_active"] = _panicHookInstalled;
            res["focus_hook_active"] = (_focusTelemetry != null && _focusTelemetry.IsHookActive);
            res["policy_loaded"] = (_policyGuard != null && _policyGuard.PolicyLoaded);
            res["policy_source"] = _policyGuard != null ? _policyGuard.PolicySource : "unavailable";
            res["stop_overlay_available"] = !string.IsNullOrEmpty(overlayExe) && File.Exists(overlayExe);
            res["synthetic_pointer"] = doctor["synthetic_pointer"];
            res["doctor"] = doctor;
            res["cached_snapshots"] = _snapshots.Count;
            res["cached_element_refs"] = _refLookup.Count;
            res["clr_version"] = Environment.Version.ToString();
            res["is_64bit_process"] = Environment.Is64BitProcess;
            return res;
        }

        private static IntPtr ParseHwndValue(object rawVal)
        {
            if (rawVal == null) return IntPtr.Zero;
            if (rawVal is IntPtr) return (IntPtr)rawVal;
            if (rawVal is int) return new IntPtr((int)rawVal);
            if (rawVal is long) return new IntPtr((long)rawVal);
            if (rawVal is uint) return new IntPtr((long)(uint)rawVal);
            if (rawVal is ulong) return new IntPtr(unchecked((long)(ulong)rawVal));
            if (rawVal is decimal) return new IntPtr((long)(decimal)rawVal);

            string hwndStr = rawVal.ToString().Trim();
            if (hwndStr.Length == 0) return IntPtr.Zero;

            long val = 0;
            if (hwndStr.StartsWith("0x", StringComparison.OrdinalIgnoreCase))
            {
                if (long.TryParse(hwndStr.Substring(2).Trim(), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out val))
                {
                    return new IntPtr(val);
                }
            }
            else if (long.TryParse(hwndStr, NumberStyles.Integer, CultureInfo.InvariantCulture, out val))
            {
                return new IntPtr(val);
            }
            return IntPtr.Zero;
        }

        private IntPtr FindDesktopWindowHwnd()
        {
            IntPtr progman = NativeMethods.FindWindowW("Progman", null);
            if (progman != IntPtr.Zero &&
                NativeMethods.FindWindowExW(progman, IntPtr.Zero, "SHELLDLL_DefView", null) != IntPtr.Zero)
            {
                return progman;
            }

            IntPtr workerDesktop = IntPtr.Zero;
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                string cls = NativeMethods.GetWindowClass(hWnd);
                if (string.Equals(cls, "WorkerW", StringComparison.Ordinal) &&
                    NativeMethods.FindWindowExW(hWnd, IntPtr.Zero, "SHELLDLL_DefView", null) != IntPtr.Zero)
                {
                    workerDesktop = hWnd;
                    return false;
                }
                return true;
            });

            return workerDesktop != IntPtr.Zero ? workerDesktop : progman;
        }

        private IntPtr FindTopmostVisibleByClasses(string[] classNames)
        {
            if (classNames == null || classNames.Length == 0) return IntPtr.Zero;
            IntPtr found = IntPtr.Zero;
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc) || (rc.Right - rc.Left) <= 2 || (rc.Bottom - rc.Top) <= 2)
                {
                    return true;
                }
                string cls = NativeMethods.GetWindowClass(hWnd);
                for (int i = 0; i < classNames.Length; i++)
                {
                    if (string.Equals(cls, classNames[i], StringComparison.OrdinalIgnoreCase))
                    {
                        found = hWnd;
                        return false;
                    }
                }
                return true;
            });
            return found;
        }

        private IntPtr ResolveShellTargetHwnd(string rawTarget)
        {
            if (string.IsNullOrWhiteSpace(rawTarget)) return IntPtr.Zero;
            string t = rawTarget.Trim().ToLowerInvariant();
            switch (t)
            {
                case "taskbar":
                case "tray":
                case "system_tray":
                case "barra_applicazioni":
                    return NativeMethods.FindWindowW("Shell_TrayWnd", null);
                case "taskbar_secondary":
                case "secondary_taskbar":
                    return FindTopmostVisibleByClasses(new string[] { "Shell_SecondaryTrayWnd" });
                case "tray_overflow":
                case "overflow":
                case "hidden_icons":
                    return FindTopmostVisibleByClasses(new string[] { "TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow" });
                case "desktop":
                    return FindDesktopWindowHwnd();
                case "context_menu":
                case "popup":
                case "menu":
                {
                    IntPtr win32Menu = FindTopmostVisibleByClasses(new string[] { "#32768" });
                    if (win32Menu != IntPtr.Zero)
                    {
                        return win32Menu;
                    }
                    return FindTopmostVisibleByClasses(new string[] {
                        "Microsoft.UI.Content.PopupWindowSiteBridge",
                        "Xaml_WindowedPopupClass",
                        "DropDown",
                        "ComboLBox"
                    });
                }
                case "start_menu":
                case "start":
                case "search":
                    return FindTopmostVisibleByProcesses(new string[] { "StartMenuExperienceHost", "SearchHost" });
                default:
                    return IntPtr.Zero;
            }
        }

        private IntPtr FindTopmostVisibleByProcesses(string[] processNames)
        {
            if (processNames == null || processNames.Length == 0) return IntPtr.Zero;
            IntPtr found = IntPtr.Zero;
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc) || (rc.Right - rc.Left) <= 2 || (rc.Bottom - rc.Top) <= 2)
                {
                    return true;
                }
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out pid);
                string exePath = NativeMethods.QueryProcessExePath(pid);
                string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
                for (int i = 0; i < processNames.Length; i++)
                {
                    if (procName.IndexOf(processNames[i], StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        found = hWnd;
                        return false;
                    }
                }
                return true;
            });
            return found;
        }

        private Dictionary<string, object> BuildWindowBriefDict(IntPtr hWnd)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["hwnd"] = FormatHwnd(hWnd);
            d["hwnd_int"] = hWnd.ToInt64();
            if (hWnd == IntPtr.Zero || !NativeMethods.IsWindow(hWnd))
            {
                return d;
            }
            uint pid = 0;
            NativeMethods.GetWindowThreadProcessId(hWnd, out pid);
            string exePath = NativeMethods.QueryProcessExePath(pid);
            string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)pid);
            string clsName = NativeMethods.GetWindowClass(hWnd);
            d["pid"] = (int)pid;
            d["process"] = ShortProcName(procName);
            d["title"] = NativeMethods.GetWindowTitle(hWnd);
            d["class_name"] = clsName;
            TrackKnownWindowMetadata(hWnd, clsName, procName);
            return d;
        }

        private string BuildTargetWindowNotFoundMessage(string context)
        {
            IntPtr fg = NativeMethods.GetForegroundWindow();
            string fgBrief = BuildWindowBriefString(fg);
            List<string> topWins = new List<string>();
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (topWins.Count >= 5) return false;
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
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
                if (IsAntigravityProcess(procName, exePath))
                {
                    return true;
                }
                string title = TruncateTitle(NativeMethods.GetWindowTitle(hWnd), 40);
                if (string.IsNullOrEmpty(title) && string.IsNullOrEmpty(procName))
                {
                    return true;
                }
                topWins.Add(FormatHwnd(hWnd) + "|" + ShortProcName(procName) + "|" + title);
                return true;
            });
            string prefix = string.IsNullOrEmpty(context) ? "Target window not found" : ("Target window not found for " + context);
            return prefix + ". foreground_now=" + fgBrief + "; visible_windows=[" + string.Join(", ", topWins.ToArray()) + "]";
        }

        private IntPtr ResolveWindowHwnd(Dictionary<string, object> p)
        {
            if (p != null && p.ContainsKey("hwnd") && p["hwnd"] != null)
            {
                IntPtr parsedHwnd = ParseHwndValue(p["hwnd"]);
                if (parsedHwnd != IntPtr.Zero)
                {
                    return parsedHwnd;
                }
            }

            string wantTarget = GetStringParam(p, "target", GetStringParam(p, "shell_target", "")).Trim();
            if (wantTarget.Length > 0)
            {
                IntPtr shellHwnd = ResolveShellTargetHwnd(wantTarget);
                if (shellHwnd != IntPtr.Zero)
                {
                    return shellHwnd;
                }
            }

            bool excludeHarness = GetExcludeHarnessParam(p, true);
            string wantClass = GetStringParam(p, "class_name", GetStringParam(p, "filter_class", "")).Trim();
            if (wantClass.Length > 0)
            {
                IntPtr exactClassHwnd = IntPtr.Zero;
                IntPtr subClassHwnd = IntPtr.Zero;
                EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                {
                    if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                    {
                        return true;
                    }
                    NativeMethods.RECT rc;
                    if (!NativeMethods.GetWindowRect(hWnd, out rc) || (rc.Right - rc.Left) <= 0 || (rc.Bottom - rc.Top) <= 0)
                    {
                        return true;
                    }
                    string cls = NativeMethods.GetWindowClass(hWnd);
                    if (string.Equals(cls, wantClass, StringComparison.OrdinalIgnoreCase))
                    {
                        exactClassHwnd = hWnd;
                        return false;
                    }
                    if (subClassHwnd == IntPtr.Zero && cls.IndexOf(wantClass, StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        subClassHwnd = hWnd;
                    }
                    return true;
                });
                if (exactClassHwnd != IntPtr.Zero) return exactClassHwnd;
                if (subClassHwnd != IntPtr.Zero) return subClassHwnd;
            }

            string wantProc = GetStringParam(p, "process", GetStringParam(p, "process_name", GetStringParam(p, "filter_process", ""))).Trim();
            string wantProcBase = wantProc.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) && wantProc.Length > 4
                ? wantProc.Substring(0, wantProc.Length - 4)
                : wantProc;
            string wantTitle = GetStringParam(p, "title", GetStringParam(p, "title_contains", GetStringParam(p, "filter_title", ""))).Trim();
            if (wantProc.Length == 0 && wantTitle.Length == 0)
            {
                return IntPtr.Zero;
            }

            IntPtr matchedActive = IntPtr.Zero;
            IntPtr matchedMinimized = IntPtr.Zero;
            IntPtr matchedEmptyFrameHost = IntPtr.Zero;
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                bool isMin = NativeMethods.IsIconic(hWnd);
                string clsName = NativeMethods.GetWindowClass(hWnd);
                bool isUwpCoreWin = string.Equals(clsName, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase);
                if (!NativeMethods.IsWindowVisible(hWnd) || (!isMin && !isUwpCoreWin && NativeMethods.IsWindowCloaked(hWnd)))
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
                string title = NativeMethods.GetWindowTitle(hWnd);
                bool isFrameHost = procName.StartsWith("ApplicationFrameHost", StringComparison.OrdinalIgnoreCase);
                bool hasCoreWindowChild = false;
                if (isFrameHost)
                {
                    NativeMethods.EnumChildWindows(hWnd, delegate(IntPtr childHwnd, IntPtr lParamCore)
                    {
                        string cCls = NativeMethods.GetWindowClass(childHwnd);
                        if (string.Equals(cCls, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase))
                        {
                            hasCoreWindowChild = true;
                            return false;
                        }
                        return true;
                    }, IntPtr.Zero);
                }

                bool procMatched = (wantProc.Length == 0) ||
                    procName.IndexOf(wantProc, StringComparison.OrdinalIgnoreCase) >= 0 ||
                    (wantProcBase.Length > 0 && procName.IndexOf(wantProcBase, StringComparison.OrdinalIgnoreCase) >= 0);
                if (!procMatched)
                {
                    bool childMatched = false;
                    if (isFrameHost)
                    {
                        NativeMethods.EnumChildWindows(hWnd, delegate(IntPtr childHwnd, IntPtr lParamChild)
                        {
                            uint cPid = 0;
                            NativeMethods.GetWindowThreadProcessId(childHwnd, out cPid);
                            if (cPid != 0 && cPid != pid)
                            {
                                string cProc = GetProcessNameSafe((int)cPid);
                                if (cProc.IndexOf(wantProc, StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    (wantProcBase.Length > 0 && cProc.IndexOf(wantProcBase, StringComparison.OrdinalIgnoreCase) >= 0))
                                {
                                    childMatched = true;
                                    return false;
                                }
                            }
                            return true;
                        }, IntPtr.Zero);

                        if (!childMatched &&
                            (wantProc.IndexOf("calc", StringComparison.OrdinalIgnoreCase) >= 0) &&
                            (title.IndexOf("Calcolatrice", StringComparison.OrdinalIgnoreCase) >= 0 ||
                             title.IndexOf("Calculator", StringComparison.OrdinalIgnoreCase) >= 0))
                        {
                            childMatched = true;
                        }
                    }

                    if (!childMatched)
                    {
                        return true;
                    }
                }
                if (wantTitle.Length > 0 && title.IndexOf(wantTitle, StringComparison.OrdinalIgnoreCase) < 0)
                {
                    return true;
                }

                if (!NativeMethods.IsIconic(hWnd))
                {
                    if (isFrameHost && !hasCoreWindowChild)
                    {
                        if (matchedEmptyFrameHost == IntPtr.Zero)
                        {
                            matchedEmptyFrameHost = hWnd;
                        }
                        return true;
                    }
                    matchedActive = hWnd;
                    return false;
                }
                if (matchedMinimized == IntPtr.Zero)
                {
                    matchedMinimized = hWnd;
                }
                return true;
            });

            if (matchedActive != IntPtr.Zero) return matchedActive;
            if (matchedMinimized != IntPtr.Zero) return matchedMinimized;
            return matchedEmptyFrameHost;
        }

        private static bool GetExcludeHarnessParam(Dictionary<string, object> p, bool defaultVal)
        {
            if (p != null)
            {
                if (p.ContainsKey("exclude_harness") && p["exclude_harness"] != null)
                {
                    return GetBoolParam(p, "exclude_harness", defaultVal);
                }
                if (p.ContainsKey("exclude_antigravity") && p["exclude_antigravity"] != null)
                {
                    return GetBoolParam(p, "exclude_antigravity", defaultVal);
                }
            }
            return defaultVal;
        }

        private static string GetProcessNameSafe(int pid)
        {
            if (pid <= 0) return "";
            try
            {
                using (Process proc = Process.GetProcessById(pid))
                {
                    return proc.ProcessName ?? "";
                }
            }
            catch
            {
                return "";
            }
        }

        private static string FormatHwnd(IntPtr hwnd)
        {
            return "0x" + hwnd.ToInt64().ToString("X");
        }

        private static Dictionary<string, object> BuildBoundsDict(NativeMethods.RECT rc)
        {
            Dictionary<string, object> b = new Dictionary<string, object>();
            int w = rc.Right - rc.Left;
            int h = rc.Bottom - rc.Top;
            b["x"] = rc.Left;
            b["y"] = rc.Top;
            b["w"] = w;
            b["h"] = h;
            b["cx"] = rc.Left + (w / 2);
            b["cy"] = rc.Top + (h / 2);
            return b;
        }

    }
}
