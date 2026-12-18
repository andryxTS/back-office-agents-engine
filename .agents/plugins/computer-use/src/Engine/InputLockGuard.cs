// ============================================================================
// Engine/InputLockGuard.cs
// Selective Low-Level Input Guard (WH_KEYBOARD_LL + WH_MOUSE_LL) & Watchdog
// Compatible with C# 5 / .NET Framework 4.x (csc.exe v4.0.30319)
// ============================================================================
using System;
using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace Antigravity.ComputerUse
{
    public static class InputLockGuard
    {
        // ====================================================================
        // Mandatory Public Contract (shared with ActionDispatcher / MouseKeyboardDispatcher)
        // ====================================================================
        public const uint AiMagicTagValue = 0x41475931u;
        public static readonly IntPtr AiMagicTagIntPtr = new IntPtr(0x41475931);
        public static readonly UIntPtr AiMagicTagUIntPtr = new UIntPtr(0x41475931u);

        private const string SHARED_MMF_NAME = "Local\\AntigravityComputerUseSharedState";
        private const string OVERLAY_RECTS_MMF_NAME = "Local\\AntigravityComputerUseOverlayRects";
        private const string SHARED_STOP_EVENT_NAME = "Local\\AntigravityComputerUseStopEvent";
        private const string SHARED_STATE_EVENT_NAME = "Local\\AntigravityComputerUseStateEvent";

        private const int SHARED_MMF_SIZE = 256;
        private const int MMF_OFFSET_STATE = 0;
        private const int MMF_OFFSET_SUPPRESS_ESC = 4;
        private const int MMF_OFFSET_STOP_REQUESTED = 8;
        private const int MMF_OFFSET_LAST_ACTIVE_TICKS = 16;
        private const int MMF_OFFSET_VISUAL_LEVEL = 28;
        private const int MMF_OFFSET_APP_LABEL_LEN = 32;
        private const int MMF_OFFSET_APP_LABEL_BYTES = 36;
        private const int MMF_OFFSET_STOP_SEQ = 156;

        private const int DEFAULT_WATCHDOG_MS = 4500;
        private const int MAX_WATCHDOG_MS = 5000;

        // ====================================================================
        // Private Win32 P/Invokes (keeps NativeMethods.cs untouched)
        // ====================================================================
        private static class HookNative
        {
            public const int WH_KEYBOARD_LL = 13;
            public const int WH_MOUSE_LL = 14;

            public const uint WM_QUIT = 0x0012;
            public const uint WM_KEYDOWN = 0x0100;
            public const uint WM_KEYUP = 0x0101;
            public const uint WM_SYSKEYDOWN = 0x0104;
            public const uint WM_SYSKEYUP = 0x0105;

            public const uint WM_LBUTTONDOWN = 0x0201;
            public const uint WM_LBUTTONUP = 0x0202;
            public const uint WM_RBUTTONDOWN = 0x0204;

            public const uint WM_APP_SYNC_MOUSE_HOOK = 0x8001;

            public const uint VK_TAB = 0x09;
            public const uint VK_MENU = 0x12;
            public const uint VK_PAUSE = 0x13;
            public const uint VK_ESCAPE = 0x1B;
            public const uint VK_LWIN = 0x5B;
            public const uint VK_RWIN = 0x5C;

            public const uint GA_ROOT = 2;

            public const uint LLKHF_LOWER_IL_INJECTED = 0x00000002;
            public const uint LLKHF_INJECTED = 0x00000010;
            public const uint LLMHF_INJECTED = 0x00000001;
            public const uint LLMHF_LOWER_IL_INJECTED = 0x00000002;

            [StructLayout(LayoutKind.Sequential)]
            public struct POINT
            {
                public int X;
                public int Y;
            }

            [StructLayout(LayoutKind.Sequential)]
            public struct KBDLLHOOKSTRUCT
            {
                public uint vkCode;
                public uint scanCode;
                public uint flags;
                public uint time;
                public IntPtr dwExtraInfo;
            }

            [StructLayout(LayoutKind.Sequential)]
            public struct MSLLHOOKSTRUCT
            {
                public POINT pt;
                public uint mouseData;
                public uint flags;
                public uint time;
                public IntPtr dwExtraInfo;
            }

            [StructLayout(LayoutKind.Sequential)]
            public struct MSG
            {
                public IntPtr hwnd;
                public uint message;
                public IntPtr wParam;
                public IntPtr lParam;
                public uint time;
                public POINT pt;
            }

            public delegate IntPtr LowLevelHookProc(int nCode, IntPtr wParam, IntPtr lParam);

            [DllImport("kernel32.dll")]
            public static extern uint GetCurrentThreadId();

            [DllImport("kernel32.dll")]
            public static extern ulong GetTickCount64();

            [DllImport("user32.dll")]
            public static extern short GetAsyncKeyState(int vKey);

            [DllImport("user32.dll")]
            public static extern IntPtr WindowFromPoint(POINT Point);

            [DllImport("user32.dll")]
            public static extern IntPtr GetAncestor(IntPtr hwnd, uint gaFlags);

            [DllImport("user32.dll", CharSet = CharSet.Unicode)]
            public static extern int GetClassNameW(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

            [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
            public static extern IntPtr GetModuleHandle(string lpModuleName);

            [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
            public static extern IntPtr SetWindowsHookEx(int idHook, LowLevelHookProc lpfn, IntPtr hMod, uint dwThreadId);

            [DllImport("user32.dll", SetLastError = true)]
            [return: MarshalAs(UnmanagedType.Bool)]
            public static extern bool UnhookWindowsHookEx(IntPtr hhk);

            [DllImport("user32.dll")]
            public static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);

            [DllImport("user32.dll")]
            public static extern int GetMessage(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax);

            [DllImport("user32.dll")]
            public static extern bool TranslateMessage(ref MSG lpMsg);

            [DllImport("user32.dll")]
            public static extern IntPtr DispatchMessage(ref MSG lpMsg);

            [DllImport("user32.dll", SetLastError = true)]
            public static extern bool PostThreadMessage(uint idThread, uint Msg, IntPtr wParam, IntPtr lParam);

            [DllImport("user32.dll", SetLastError = true)]
            public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

            [DllImport("shcore.dll")]
            public static extern int SetProcessDpiAwareness(int awareness);

            [DllImport("user32.dll", SetLastError = true)]
            public static extern bool SetProcessDPIAware();
        }

        private static readonly object _syncLock = new object();
        private static readonly object _ipcLock = new object();
        private static readonly object _passiveClickLock = new object();

        private static volatile bool _initialized = false;
        private static volatile bool _shuttingDown = false;
        private static volatile bool _physicalLockActive = false;
        private static volatile bool _passiveMouseObserverActive = false;
        private static volatile bool _keyboardHookInstalled = false;
        private static volatile bool _mouseHookInstalled = false;

        private static long _lastUserWindowSwitchTicks = 0;
        private static long _lastUserMouseClickTicks = 0;
        private static int _lastUserMouseClickX = 0;
        private static int _lastUserMouseClickY = 0;
        private static bool _lastUserClickWasTaskbarOrPreview = false;

        // Preallocated buffer used exclusively on the single-threaded hook pump (zero hot-path allocations)
        private static readonly StringBuilder _hookClassNameBuf = new StringBuilder(64);
        private static readonly string[] _taskbarAndPreviewClasses = new string[]
        {
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "TaskListThumbnailWnd",
            "TaskListOverlayWnd",
            "XamlExplorerHostIslandWindow",
            "MultitaskingViewFrame"
        };

        private static int _scopeDepth = 0;
        private static long _activeGeneration = 0;
        private static long _watchdogDeadlineTicks = 0;
        private static Timer _watchdogTimer = null;

        private static Thread _hookThread = null;
        private static uint _hookThreadId = 0;
        private static ManualResetEvent _hookReadyEvent = new ManualResetEvent(false);
        private static AutoResetEvent _mouseSyncEvent = new AutoResetEvent(false);

        private static IntPtr _keyboardHookHandle = IntPtr.Zero;
        private static IntPtr _mouseHookHandle = IntPtr.Zero;
        private static HookNative.LowLevelHookProc _keyboardHookDelegate = null;
        private static HookNative.LowLevelHookProc _mouseHookDelegate = null;

        private static Func<bool> _isActiveMutationFn = null;
        private static Func<bool> _isEscSuppressedFn = null;
        private static Action<string> _onPanicStopFn = null;

        private static MemoryMappedFile _sharedMmf = null;
        private static MemoryMappedViewAccessor _sharedView = null;
        private static MemoryMappedFile _rectsMmf = null;
        private static MemoryMappedViewAccessor _rectsView = null;
        private static EventWaitHandle _stopEvent = null;
        private static EventWaitHandle _stateEvent = null;

        public static bool IsPhysicalLockActive
        {
            get
            {
                if (!_physicalLockActive) return false;
                long deadline = Interlocked.Read(ref _watchdogDeadlineTicks);
                if (deadline > 0 && DateTime.UtcNow.Ticks >= deadline)
                {
                    TriggerWatchdogRelease();
                    return false;
                }
                return _physicalLockActive;
            }
        }

        public static bool IsKeyboardHookInstalled
        {
            get { return _keyboardHookInstalled; }
        }

        public static long GetNowTickMs()
        {
            return (long)HookNative.GetTickCount64();
        }

        public static long LastUserWindowSwitchTicks
        {
            get { return Interlocked.Read(ref _lastUserWindowSwitchTicks); }
        }

        public static void GetLastUserMouseClick(out long ticksMs, out int x, out int y, out bool wasTaskbarOrPreview)
        {
            lock (_passiveClickLock)
            {
                ticksMs = _lastUserMouseClickTicks;
                x = _lastUserMouseClickX;
                y = _lastUserMouseClickY;
                wasTaskbarOrPreview = _lastUserClickWasTaskbarOrPreview;
            }
        }

        public static void SetPassiveMouseObserver(bool active)
        {
            if (active)
            {
                EnsureInitialized();
            }

            bool needSync = false;
            lock (_syncLock)
            {
                if (_shuttingDown)
                {
                    _passiveMouseObserverActive = false;
                    return;
                }
                if (_passiveMouseObserverActive != active)
                {
                    _passiveMouseObserverActive = active;
                    needSync = true;
                }
            }

            if (needSync)
            {
                PostSyncMouseHook();
            }
        }

        public static void EnsureDpiAwareness()
        {
            try
            {
                if (HookNative.SetProcessDpiAwarenessContext(new IntPtr(-4))) return;
            }
            catch
            {
            }
            try
            {
                if (HookNative.SetProcessDpiAwareness(2) == 0) return;
            }
            catch
            {
            }
            try
            {
                HookNative.SetProcessDPIAware();
            }
            catch
            {
            }
        }

        internal static void Initialize(
            Func<bool> isActiveMutationFn,
            Func<bool> isEscSuppressedFn,
            Action<string> onPanicStopFn)
        {
            lock (_syncLock)
            {
                _isActiveMutationFn = isActiveMutationFn;
                _isEscSuppressedFn = isEscSuppressedFn;
                _onPanicStopFn = onPanicStopFn;
                _shuttingDown = false;
            }
            EnsureInitialized();
        }

        internal static bool WaitForHookReady(int timeoutMs)
        {
            try
            {
                return _hookReadyEvent.WaitOne(timeoutMs);
            }
            catch
            {
                return false;
            }
        }

        private static void EnsureInitialized()
        {
            if (_initialized && !_shuttingDown && _hookThread != null && _hookThread.IsAlive)
            {
                return;
            }

            lock (_syncLock)
            {
                if (_initialized && !_shuttingDown && _hookThread != null && _hookThread.IsAlive)
                {
                    return;
                }

                _shuttingDown = false;
                EnsureDpiAwareness();
                EnsureIpcOpen();

                if (_keyboardHookDelegate == null)
                {
                    _keyboardHookDelegate = new HookNative.LowLevelHookProc(KeyboardHookCallback);
                }
                if (_mouseHookDelegate == null)
                {
                    _mouseHookDelegate = new HookNative.LowLevelHookProc(MouseHookCallback);
                }

                if (_hookThread == null || !_hookThread.IsAlive)
                {
                    _hookReadyEvent.Reset();
                    _hookThreadId = 0;
                    _hookThread = new Thread(new ThreadStart(HookThreadMain));
                    _hookThread.IsBackground = true;
                    _hookThread.Priority = ThreadPriority.Highest;
                    _hookThread.Name = "ComputerUseInputLockHookThread";
                    _hookThread.Start();
                }

                _initialized = true;
            }

            try
            {
                _hookReadyEvent.WaitOne(150);
            }
            catch
            {
            }
        }

        private static void EnsureIpcOpen()
        {
            lock (_ipcLock)
            {
                try
                {
                    if (_sharedMmf == null)
                    {
                        _sharedMmf = MemoryMappedFile.CreateOrOpen(SHARED_MMF_NAME, SHARED_MMF_SIZE, MemoryMappedFileAccess.ReadWrite);
                    }
                    if (_sharedView == null && _sharedMmf != null)
                    {
                        _sharedView = _sharedMmf.CreateViewAccessor(0, SHARED_MMF_SIZE, MemoryMappedFileAccess.ReadWrite);
                    }
                }
                catch
                {
                }

                try
                {
                    if (_rectsMmf == null)
                    {
                        _rectsMmf = MemoryMappedFile.CreateOrOpen(OVERLAY_RECTS_MMF_NAME, 64, MemoryMappedFileAccess.ReadWrite);
                    }
                    if (_rectsView == null && _rectsMmf != null)
                    {
                        _rectsView = _rectsMmf.CreateViewAccessor(0, 64, MemoryMappedFileAccess.ReadWrite);
                    }
                }
                catch
                {
                }

                try
                {
                    if (_stopEvent == null)
                    {
                        _stopEvent = new EventWaitHandle(false, EventResetMode.ManualReset, SHARED_STOP_EVENT_NAME);
                    }
                    if (_stateEvent == null)
                    {
                        _stateEvent = new EventWaitHandle(false, EventResetMode.AutoReset, SHARED_STATE_EVENT_NAME);
                    }
                }
                catch
                {
                }
            }
        }

        public static IDisposable EnterScope(int watchdogMs = DEFAULT_WATCHDOG_MS)
        {
            EnsureInitialized();

            int clampedMs = watchdogMs;
            if (clampedMs <= 0) clampedMs = DEFAULT_WATCHDOG_MS;
            if (clampedMs > MAX_WATCHDOG_MS) clampedMs = MAX_WATCHDOG_MS;

            long tokenGen;
            bool becameActive = false;

            lock (_syncLock)
            {
                if (_shuttingDown)
                {
                    return NoopDisposable.Instance;
                }

                long nowTicks = DateTime.UtcNow.Ticks;
                long newDeadline = nowTicks + (long)clampedMs * TimeSpan.TicksPerMillisecond;

                if (_scopeDepth == 0)
                {
                    _activeGeneration++;
                    _scopeDepth = 1;
                    Interlocked.Exchange(ref _watchdogDeadlineTicks, newDeadline);
                    _physicalLockActive = true;
                    becameActive = true;
                    ScheduleWatchdogLocked(clampedMs);
                }
                else
                {
                    _scopeDepth++;
                    long curDeadline = Interlocked.Read(ref _watchdogDeadlineTicks);
                    if (newDeadline > curDeadline)
                    {
                        long maxDeadline = nowTicks + (long)MAX_WATCHDOG_MS * TimeSpan.TicksPerMillisecond;
                        long cappedDeadline = newDeadline < maxDeadline ? newDeadline : maxDeadline;
                        Interlocked.Exchange(ref _watchdogDeadlineTicks, cappedDeadline);
                        int remainMs = (int)Math.Max(25L, (cappedDeadline - nowTicks) / TimeSpan.TicksPerMillisecond);
                        ScheduleWatchdogLocked(remainMs);
                    }
                }

                tokenGen = _activeGeneration;
            }

            if (becameActive)
            {
                SetMmfVisualLevelOnLock();
                PostSyncMouseHook();
                WaitMouseHookSynced(true, 60);
            }

            return new ScopeToken(tokenGen);
        }

        public static void RefreshWatchdog(int watchdogMs = DEFAULT_WATCHDOG_MS)
        {
            int clampedMs = watchdogMs;
            if (clampedMs <= 0) clampedMs = DEFAULT_WATCHDOG_MS;
            if (clampedMs > MAX_WATCHDOG_MS) clampedMs = MAX_WATCHDOG_MS;

            long nowTicks = DateTime.UtcNow.Ticks;
            bool refreshed = false;

            lock (_syncLock)
            {
                if (_shuttingDown || !_physicalLockActive || _scopeDepth <= 0)
                {
                    return;
                }

                long newDeadline = nowTicks + (long)clampedMs * TimeSpan.TicksPerMillisecond;
                Interlocked.Exchange(ref _watchdogDeadlineTicks, newDeadline);
                ScheduleWatchdogLocked(clampedMs);
                refreshed = true;
            }

            if (refreshed)
            {
                EnsureIpcOpen();
                lock (_ipcLock)
                {
                    try
                    {
                        if (_sharedView != null)
                        {
                            int curState = _sharedView.ReadInt32(MMF_OFFSET_STATE);
                            int stopReq = _sharedView.ReadInt32(MMF_OFFSET_STOP_REQUESTED);
                            if (curState != 2 && curState != 3 && stopReq == 0)
                            {
                                if (curState == 0)
                                {
                                    _sharedView.Write(MMF_OFFSET_STATE, 1);
                                }
                                _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 2);
                                _sharedView.Write(MMF_OFFSET_LAST_ACTIVE_TICKS, nowTicks);
                            }
                        }
                    }
                    catch
                    {
                    }
                }
            }
        }

        internal static void ForceReleaseOnPanicStop()
        {
            bool released = false;
            lock (_syncLock)
            {
                if (_physicalLockActive || _scopeDepth > 0)
                {
                    _activeGeneration++;
                    _scopeDepth = 0;
                    _physicalLockActive = false;
                    Interlocked.Exchange(ref _watchdogDeadlineTicks, 0L);
                    CancelWatchdogLocked();
                    released = true;
                }
            }

            if (released)
            {
                PostSyncMouseHook();
            }
        }

        internal static void Shutdown()
        {
            Thread threadToJoin = null;
            uint tid = 0;

            lock (_syncLock)
            {
                _shuttingDown = true;
                _activeGeneration++;
                _scopeDepth = 0;
                _physicalLockActive = false;
                _passiveMouseObserverActive = false;
                Interlocked.Exchange(ref _watchdogDeadlineTicks, 0L);
                CancelWatchdogLocked();
                tid = _hookThreadId;
                _hookThreadId = 0;
                threadToJoin = _hookThread;
                _hookThread = null;
                _initialized = false;
            }

            if (tid != 0)
            {
                try
                {
                    HookNative.PostThreadMessage(tid, HookNative.WM_QUIT, IntPtr.Zero, IntPtr.Zero);
                }
                catch
                {
                }
            }

            if (threadToJoin != null && threadToJoin.IsAlive && Thread.CurrentThread != threadToJoin)
            {
                try
                {
                    threadToJoin.Join(300);
                }
                catch
                {
                }
            }

            lock (_ipcLock)
            {
                try { if (_sharedView != null) { _sharedView.Dispose(); _sharedView = null; } } catch { }
                try { if (_sharedMmf != null) { _sharedMmf.Dispose(); _sharedMmf = null; } } catch { }
                try { if (_rectsView != null) { _rectsView.Dispose(); _rectsView = null; } } catch { }
                try { if (_rectsMmf != null) { _rectsMmf.Dispose(); _rectsMmf = null; } } catch { }
                try { if (_stopEvent != null) { _stopEvent.Dispose(); _stopEvent = null; } } catch { }
                try { if (_stateEvent != null) { _stateEvent.Dispose(); _stateEvent = null; } } catch { }
            }
        }

        private static void ExitScope(long tokenGen)
        {
            bool released = false;
            lock (_syncLock)
            {
                if (tokenGen != _activeGeneration || _scopeDepth <= 0)
                {
                    return;
                }
                _scopeDepth--;
                if (_scopeDepth == 0)
                {
                    _activeGeneration++;
                    _physicalLockActive = false;
                    Interlocked.Exchange(ref _watchdogDeadlineTicks, 0L);
                    CancelWatchdogLocked();
                    released = true;
                }
            }

            if (released)
            {
                PostSyncMouseHook();
                RestoreMmfVisualLevelAfterUnlock();
            }
        }

        private static void ScheduleWatchdogLocked(int delayMs)
        {
            if (delayMs < 20) delayMs = 20;
            if (_watchdogTimer == null)
            {
                _watchdogTimer = new Timer(new TimerCallback(OnWatchdogTimer), null, delayMs, Timeout.Infinite);
            }
            else
            {
                _watchdogTimer.Change(delayMs, Timeout.Infinite);
            }
        }

        private static void CancelWatchdogLocked()
        {
            if (_watchdogTimer != null)
            {
                try
                {
                    _watchdogTimer.Change(Timeout.Infinite, Timeout.Infinite);
                }
                catch
                {
                }
            }
        }

        private static void OnWatchdogTimer(object state)
        {
            TriggerWatchdogRelease();
        }

        private static void TriggerWatchdogRelease()
        {
            bool released = false;
            lock (_syncLock)
            {
                if (_physicalLockActive || _scopeDepth > 0)
                {
                    long deadline = Interlocked.Read(ref _watchdogDeadlineTicks);
                    if (deadline > 0 && DateTime.UtcNow.Ticks >= deadline)
                    {
                        _activeGeneration++;
                        _scopeDepth = 0;
                        _physicalLockActive = false;
                        Interlocked.Exchange(ref _watchdogDeadlineTicks, 0L);
                        CancelWatchdogLocked();
                        released = true;
                    }
                }
            }

            if (released)
            {
                PostSyncMouseHook();
                RestoreMmfVisualLevelAfterUnlock();
            }
        }

        private static void TriggerPanicStopAndRelease(string source)
        {
            ForceReleaseOnPanicStop();

            lock (_ipcLock)
            {
                try
                {
                    if (_sharedView != null)
                    {
                        int nextSeq = _sharedView.ReadInt32(MMF_OFFSET_STOP_SEQ) + 1;
                        _sharedView.Write(MMF_OFFSET_STOP_SEQ, nextSeq);
                        _sharedView.Write(MMF_OFFSET_STOP_REQUESTED, 1);
                        _sharedView.Write(MMF_OFFSET_STATE, 2);
                        _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                    }
                    if (_stopEvent != null) _stopEvent.Set();
                    if (_stateEvent != null) _stateEvent.Set();
                }
                catch
                {
                }
            }

            Action<string> cb = _onPanicStopFn;
            if (cb != null)
            {
                try
                {
                    cb(source);
                }
                catch
                {
                }
            }
        }

        private static void SetMmfVisualLevelOnLock()
        {
            EnsureIpcOpen();
            lock (_ipcLock)
            {
                try
                {
                    if (_sharedView != null)
                    {
                        int curState = _sharedView.ReadInt32(MMF_OFFSET_STATE);
                        if (curState == 0)
                        {
                            _sharedView.Write(MMF_OFFSET_STATE, 1);
                        }
                        if (curState != 2 && curState != 3)
                        {
                            _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 2);
                        }
                        _sharedView.Write(MMF_OFFSET_LAST_ACTIVE_TICKS, DateTime.UtcNow.Ticks);
                    }
                    if (_stateEvent != null) _stateEvent.Set();
                }
                catch
                {
                }
            }
        }

        private static void RestoreMmfVisualLevelAfterUnlock()
        {
            EnsureIpcOpen();
            lock (_ipcLock)
            {
                try
                {
                    if (_sharedView != null)
                    {
                        int curState = _sharedView.ReadInt32(MMF_OFFSET_STATE);
                        int stopReq = _sharedView.ReadInt32(MMF_OFFSET_STOP_REQUESTED);
                        if (curState != 2 && curState != 3 && stopReq == 0)
                        {
                            _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 1);
                            _sharedView.Write(MMF_OFFSET_LAST_ACTIVE_TICKS, DateTime.UtcNow.Ticks);
                        }
                        else
                        {
                            _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                        }
                    }
                    if (_stateEvent != null) _stateEvent.Set();
                }
                catch
                {
                }
            }
        }

        private static void PostSyncMouseHook()
        {
            uint tid = _hookThreadId;
            if (tid != 0)
            {
                try
                {
                    HookNative.PostThreadMessage(tid, HookNative.WM_APP_SYNC_MOUSE_HOOK, IntPtr.Zero, IntPtr.Zero);
                }
                catch
                {
                }
            }
        }

        private static void WaitMouseHookSynced(bool expectedInstalled, int timeoutMs)
        {
            if (_mouseHookInstalled == expectedInstalled) return;
            try
            {
                long startTicks = DateTime.UtcNow.Ticks;
                long maxTicks = (long)timeoutMs * TimeSpan.TicksPerMillisecond;
                while (_mouseHookInstalled != expectedInstalled && !_shuttingDown)
                {
                    long elapsed = DateTime.UtcNow.Ticks - startTicks;
                    if (elapsed >= maxTicks) break;
                    int waitSlice = (int)Math.Max(1L, Math.Min(15L, (maxTicks - elapsed) / TimeSpan.TicksPerMillisecond));
                    _mouseSyncEvent.WaitOne(waitSlice);
                }
            }
            catch
            {
            }
        }

        private static void HookThreadMain()
        {
            try
            {
                _hookThreadId = HookNative.GetCurrentThreadId();
                IntPtr hMod = HookNative.GetModuleHandle(null);
                _keyboardHookHandle = HookNative.SetWindowsHookEx(
                    HookNative.WH_KEYBOARD_LL,
                    _keyboardHookDelegate,
                    hMod,
                    0);
                _keyboardHookInstalled = (_keyboardHookHandle != IntPtr.Zero);

                // Ensure message queue is created before signaling ready
                SyncMouseHookOnHookThread();
                _hookReadyEvent.Set();

                HookNative.MSG msg;
                while (HookNative.GetMessage(out msg, IntPtr.Zero, 0, 0) > 0)
                {
                    if (msg.message == HookNative.WM_QUIT)
                    {
                        break;
                    }
                    if (msg.message == HookNative.WM_APP_SYNC_MOUSE_HOOK)
                    {
                        SyncMouseHookOnHookThread();
                        continue;
                    }
                    HookNative.TranslateMessage(ref msg);
                    HookNative.DispatchMessage(ref msg);
                }
            }
            catch
            {
                _hookReadyEvent.Set();
            }
            finally
            {
                if (_mouseHookHandle != IntPtr.Zero)
                {
                    try { HookNative.UnhookWindowsHookEx(_mouseHookHandle); } catch { }
                    _mouseHookHandle = IntPtr.Zero;
                    _mouseHookInstalled = false;
                }
                if (_keyboardHookHandle != IntPtr.Zero)
                {
                    try { HookNative.UnhookWindowsHookEx(_keyboardHookHandle); } catch { }
                    _keyboardHookHandle = IntPtr.Zero;
                    _keyboardHookInstalled = false;
                }
            }
        }

        private static void SyncMouseHookOnHookThread()
        {
            bool wantInstalled = (_physicalLockActive || _passiveMouseObserverActive) && !_shuttingDown;
            if (wantInstalled && _mouseHookHandle == IntPtr.Zero)
            {
                IntPtr hMod = HookNative.GetModuleHandle(null);
                _mouseHookHandle = HookNative.SetWindowsHookEx(
                    HookNative.WH_MOUSE_LL,
                    _mouseHookDelegate,
                    hMod,
                    0);
                _mouseHookInstalled = (_mouseHookHandle != IntPtr.Zero);
            }
            else if (!wantInstalled && _mouseHookHandle != IntPtr.Zero)
            {
                try { HookNative.UnhookWindowsHookEx(_mouseHookHandle); } catch { }
                _mouseHookHandle = IntPtr.Zero;
                _mouseHookInstalled = false;
            }
            try { _mouseSyncEvent.Set(); } catch { }
        }

        private static bool IsSharedEscSuppressed()
        {
            Func<bool> fn = _isEscSuppressedFn;
            if (fn != null)
            {
                try { if (fn()) return true; } catch { }
            }
            MemoryMappedViewAccessor view = _sharedView;
            if (view != null && !_shuttingDown)
            {
                try { return view.ReadInt32(MMF_OFFSET_SUPPRESS_ESC) != 0; } catch { }
            }
            return false;
        }

        private static bool IsActiveMutationForStato1()
        {
            Func<bool> fn = _isActiveMutationFn;
            if (fn != null)
            {
                try { if (fn()) return true; } catch { }
            }
            MemoryMappedViewAccessor view = _sharedView;
            if (view != null && !_shuttingDown)
            {
                try { return view.ReadInt32(MMF_OFFSET_STATE) == 1; } catch { }
            }
            return false;
        }

        private static bool StringBuilderEqualsIgnoreCase(StringBuilder sb, string target)
        {
            if (sb == null || target == null || sb.Length != target.Length)
            {
                return false;
            }
            for (int i = 0; i < target.Length; i++)
            {
                char a = sb[i];
                char b = target[i];
                if (a != b && char.ToUpperInvariant(a) != char.ToUpperInvariant(b))
                {
                    return false;
                }
            }
            return true;
        }

        private static bool IsPointOnTaskbarOrPreview(HookNative.POINT pt)
        {
            try
            {
                IntPtr h = HookNative.WindowFromPoint(pt);
                if (h == IntPtr.Zero) return false;
                IntPtr root = HookNative.GetAncestor(h, HookNative.GA_ROOT);
                if (root != IntPtr.Zero)
                {
                    h = root;
                }
                _hookClassNameBuf.Length = 0;
                int len = HookNative.GetClassNameW(h, _hookClassNameBuf, _hookClassNameBuf.Capacity);
                if (len <= 0) return false;
                for (int i = 0; i < _taskbarAndPreviewClasses.Length; i++)
                {
                    if (StringBuilderEqualsIgnoreCase(_hookClassNameBuf, _taskbarAndPreviewClasses[i]))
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

        private static bool IsPointInAnyPanicRect(int x, int y)
        {
            MemoryMappedViewAccessor rectsView = _rectsView;
            if (rectsView == null || _shuttingDown) return false;
            try
            {
                for (int i = 0; i < 4; i++)
                {
                    int off = i * 16;
                    int left = rectsView.ReadInt32(off);
                    int top = rectsView.ReadInt32(off + 4);
                    int right = rectsView.ReadInt32(off + 8);
                    int bottom = rectsView.ReadInt32(off + 12);
                    if (right > left && bottom > top &&
                        x >= left && x < right &&
                        y >= top && y < bottom)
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

        private static IntPtr KeyboardHookCallback(int nCode, IntPtr wParam, IntPtr lParam)
        {
            try
            {
                if (nCode >= 0 && lParam != IntPtr.Zero)
                {
                    HookNative.KBDLLHOOKSTRUCT kb = (HookNative.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(
                        lParam,
                        typeof(HookNative.KBDLLHOOKSTRUCT));

                    uint msg = (uint)wParam.ToInt64();
                    bool isKeyDown = (msg == HookNative.WM_KEYDOWN || msg == HookNative.WM_SYSKEYDOWN);
                    bool isInjected = (kb.flags & HookNative.LLKHF_INJECTED) != 0 ||
                                      (kb.flags & HookNative.LLKHF_LOWER_IL_INJECTED) != 0;
                    bool isAiTagged = (kb.dwExtraInfo == AiMagicTagIntPtr);
                    bool isPanicKey = (kb.vkCode == HookNative.VK_ESCAPE || kb.vkCode == HookNative.VK_PAUSE);

                    if (_physicalLockActive)
                    {
                        MemoryMappedViewAccessor sharedView = _sharedView;
                        if (sharedView != null && !_shuttingDown)
                        {
                            try
                            {
                                if (sharedView.ReadInt32(MMF_OFFSET_STOP_REQUESTED) != 0)
                                {
                                    ForceReleaseOnPanicStop();
                                    return HookNative.CallNextHookEx(_keyboardHookHandle, nCode, wParam, lParam);
                                }
                            }
                            catch
                            {
                            }
                        }

                        long deadline = Interlocked.Read(ref _watchdogDeadlineTicks);
                        if (deadline > 0 && DateTime.UtcNow.Ticks >= deadline)
                        {
                            TriggerWatchdogRelease();
                            return HookNative.CallNextHookEx(_keyboardHookHandle, nCode, wParam, lParam);
                        }

                        // Rule 1: AI-tagged or software hook-replayed events (e.g. AHK remappers) pass
                        if (isAiTagged || isInjected)
                        {
                            return HookNative.CallNextHookEx(_keyboardHookHandle, nCode, wParam, lParam);
                        }

                        // Rule 2: Physical ESC / Pause triggers immediate PanicStop + lock release and consumes keydown
                        if (!isInjected && isPanicKey)
                        {
                            if (isKeyDown)
                            {
                                TriggerPanicStopAndRelease("WH_KEYBOARD_LL_ESC");
                                return new IntPtr(1);
                            }
                            return HookNative.CallNextHookEx(_keyboardHookHandle, nCode, wParam, lParam);
                        }

                        // Rule 3: Discard all other keyboard events while physical lock is active
                        return new IntPtr(1);
                    }
                    else
                    {
                        // Passive non-blocking tracking of intentional human window switches (Alt+Tab, Win+0..9)
                        if (isKeyDown && !isInjected && !isAiTagged)
                        {
                            if (kb.vkCode == HookNative.VK_TAB)
                            {
                                if ((HookNative.GetAsyncKeyState((int)HookNative.VK_MENU) & 0x8000) != 0)
                                {
                                    Interlocked.Exchange(ref _lastUserWindowSwitchTicks, (long)HookNative.GetTickCount64());
                                }
                            }
                            else if (kb.vkCode >= (uint)'0' && kb.vkCode <= (uint)'9')
                            {
                                if ((HookNative.GetAsyncKeyState((int)HookNative.VK_LWIN) & 0x8000) != 0 ||
                                    (HookNative.GetAsyncKeyState((int)HookNative.VK_RWIN) & 0x8000) != 0)
                                {
                                    Interlocked.Exchange(ref _lastUserWindowSwitchTicks, (long)HookNative.GetTickCount64());
                                }
                            }
                        }

                        // Stato 1 (outside physical lock): ESC / Pause panic stop consumes keydown when triggered
                        if (isKeyDown && !isInjected && !isAiTagged && isPanicKey)
                        {
                            if (IsActiveMutationForStato1() && !IsSharedEscSuppressed())
                            {
                                TriggerPanicStopAndRelease("WH_KEYBOARD_LL_ESC");
                                return new IntPtr(1);
                            }
                        }
                    }
                }
            }
            catch
            {
            }
            return HookNative.CallNextHookEx(_keyboardHookHandle, nCode, wParam, lParam);
        }

        private static IntPtr MouseHookCallback(int nCode, IntPtr wParam, IntPtr lParam)
        {
            try
            {
                if (nCode >= 0 && lParam != IntPtr.Zero)
                {
                    if (_physicalLockActive)
                    {
                        MemoryMappedViewAccessor sharedView = _sharedView;
                        if (sharedView != null && !_shuttingDown)
                        {
                            try
                            {
                                if (sharedView.ReadInt32(MMF_OFFSET_STOP_REQUESTED) != 0)
                                {
                                    ForceReleaseOnPanicStop();
                                    return HookNative.CallNextHookEx(_mouseHookHandle, nCode, wParam, lParam);
                                }
                            }
                            catch
                            {
                            }
                        }

                        long deadline = Interlocked.Read(ref _watchdogDeadlineTicks);
                        if (deadline > 0 && DateTime.UtcNow.Ticks >= deadline)
                        {
                            TriggerWatchdogRelease();
                            return HookNative.CallNextHookEx(_mouseHookHandle, nCode, wParam, lParam);
                        }

                        HookNative.MSLLHOOKSTRUCT ms = (HookNative.MSLLHOOKSTRUCT)Marshal.PtrToStructure(
                            lParam,
                            typeof(HookNative.MSLLHOOKSTRUCT));

                        // Rule 1: AI-tagged or software hook-replayed mouse events (e.g. AHK Click "Right") pass
                        bool isMouseInjected = (ms.flags & HookNative.LLMHF_INJECTED) != 0 ||
                                               (ms.flags & HookNative.LLMHF_LOWER_IL_INJECTED) != 0;
                        if (ms.dwExtraInfo == AiMagicTagIntPtr || isMouseInjected)
                        {
                            return HookNative.CallNextHookEx(_mouseHookHandle, nCode, wParam, lParam);
                        }

                        // Rule 2: User pointer inside any of the 4 corner Panic Button rects passes
                        if (IsPointInAnyPanicRect(ms.pt.X, ms.pt.Y))
                        {
                            uint msg = (uint)wParam.ToInt64();
                            if (msg == HookNative.WM_LBUTTONDOWN || msg == HookNative.WM_RBUTTONDOWN)
                            {
                                TriggerPanicStopAndRelease("WH_MOUSE_LL_PANIC_BUTTON");
                            }
                            return HookNative.CallNextHookEx(_mouseHookHandle, nCode, wParam, lParam);
                        }

                        // Rule 3: Discard all other user mouse movements/clicks/wheels while physical lock is active
                        return new IntPtr(1);
                    }
                    else if (_passiveMouseObserverActive)
                    {
                        // 100% passive mode: fast-path exit on WM_MOUSEMOVE without marshaling; never blocks
                        uint msg = (uint)wParam.ToInt64();
                        if (msg == HookNative.WM_LBUTTONDOWN || msg == HookNative.WM_LBUTTONUP)
                        {
                            HookNative.MSLLHOOKSTRUCT ms = (HookNative.MSLLHOOKSTRUCT)Marshal.PtrToStructure(
                                lParam,
                                typeof(HookNative.MSLLHOOKSTRUCT));
                            bool isMouseInjected = (ms.flags & HookNative.LLMHF_INJECTED) != 0 ||
                                                   (ms.flags & HookNative.LLMHF_LOWER_IL_INJECTED) != 0;
                            if (!isMouseInjected && ms.dwExtraInfo != AiMagicTagIntPtr)
                            {
                                bool isTaskbarOrPreview = IsPointOnTaskbarOrPreview(ms.pt);
                                long nowMs = (long)HookNative.GetTickCount64();
                                lock (_passiveClickLock)
                                {
                                    _lastUserMouseClickTicks = nowMs;
                                    _lastUserMouseClickX = ms.pt.X;
                                    _lastUserMouseClickY = ms.pt.Y;
                                    _lastUserClickWasTaskbarOrPreview = isTaskbarOrPreview;
                                }
                            }
                        }
                    }
                }
            }
            catch
            {
            }
            return HookNative.CallNextHookEx(_mouseHookHandle, nCode, wParam, lParam);
        }

        private sealed class ScopeToken : IDisposable
        {
            private readonly long _generation;
            private int _disposed = 0;

            public ScopeToken(long generation)
            {
                _generation = generation;
            }

            public void Dispose()
            {
                if (Interlocked.Exchange(ref _disposed, 1) == 0)
                {
                    ExitScope(_generation);
                }
            }
        }

        private sealed class NoopDisposable : IDisposable
        {
            public static readonly NoopDisposable Instance = new NoopDisposable();
            private NoopDisposable() { }
            public void Dispose() { }
        }
    }

    // ========================================================================
    // Cross-Process Desktop Execution Mutex Guard (Anti-Collision for Subagents)
    // ========================================================================
    public sealed class ExecutionMutexGuard : IDisposable
    {
        public const string MutexName = "Local\\Antigravity_ComputerUse_ExecLock";
        public const int DefaultTimeoutMs = 15000;

        private Mutex _mutex;
        private bool _acquired;
        private bool _wasAbandoned;
        private int _disposed;
        private readonly int _timeoutMs;

        public bool IsAcquired
        {
            get { return _acquired; }
        }

        public bool WasAbandoned
        {
            get { return _wasAbandoned; }
        }

        public int TimeoutMs
        {
            get { return _timeoutMs; }
        }

        public ExecutionMutexGuard(int timeoutMs = DefaultTimeoutMs)
        {
            _timeoutMs = timeoutMs > 0 ? timeoutMs : DefaultTimeoutMs;
            _acquired = false;
            _wasAbandoned = false;
            _disposed = 0;

            try
            {
                _mutex = new Mutex(false, MutexName);
                try
                {
                    _acquired = _mutex.WaitOne(_timeoutMs, false);
                }
                catch (AbandonedMutexException)
                {
                    // Previous owner exited unexpectedly: current thread safely owns the mutex
                    _acquired = true;
                    _wasAbandoned = true;
                }
            }
            catch
            {
                _acquired = false;
                Dispose();
            }
        }

        public static ExecutionMutexGuard Acquire(int timeoutMs = DefaultTimeoutMs)
        {
            return new ExecutionMutexGuard(timeoutMs);
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref _disposed, 1) != 0)
            {
                return;
            }

            Mutex m = _mutex;
            _mutex = null;
            if (m != null)
            {
                if (_acquired)
                {
                    try
                    {
                        m.ReleaseMutex();
                    }
                    catch
                    {
                    }
                    _acquired = false;
                }
                try
                {
                    m.Dispose();
                }
                catch
                {
                }
            }
        }
    }
}
