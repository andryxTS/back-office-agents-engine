// ============================================================================
// Module 2/9: Engine/WorkerEngine.cs
// WorkerEngine Lifecycle, Command Router & 3-Level Panic/Stop Safety System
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
    internal sealed partial class WorkerEngine : IDisposable
    {
        private IntPtr _uia2 = IntPtr.Zero;
        private bool _hasUia2 = false;
        private InteractiveDesktopScope _startupDesktopScope = null;
        private string _dpiModeLabel = "";
        private List<Dictionary<string, object>> _dpiDiagnostics = new List<Dictionary<string, object>>();
        private int _nextSnapshotId = 1;
        private readonly List<SnapshotSession> _snapshots = new List<SnapshotSession>();
        private readonly Dictionary<string, CachedElementEntry> _refLookup = new Dictionary<string, CachedElementEntry>(StringComparer.OrdinalIgnoreCase);
        private const int MAX_SNAPSHOT_LRU = 12;

        private FocusTelemetry _focusTelemetry = null;
        private PolicyGuard _policyGuard = null;
        private readonly ComScriptEngine _comScriptEngine = new ComScriptEngine();
        private readonly HashSet<long> _knownUwpHwnds = new HashSet<long>();
        private readonly HashSet<long> _recentlyMinimizedHwnds = new HashSet<long>();

        private void TrackKnownWindowMetadata(IntPtr hwnd, string className, string procName)
        {
            if (hwnd == IntPtr.Zero) return;
            bool isUwp = (!string.IsNullOrEmpty(className) &&
                          string.Equals(className, "ApplicationFrameWindow", StringComparison.OrdinalIgnoreCase)) ||
                         (!string.IsNullOrEmpty(procName) &&
                          procName.StartsWith("ApplicationFrameHost", StringComparison.OrdinalIgnoreCase));
            if (isUwp)
            {
                if (_knownUwpHwnds.Count > 256)
                {
                    _knownUwpHwnds.Clear();
                }
                _knownUwpHwnds.Add(hwnd.ToInt64());
            }
        }

        private void TrackWindowMinimizedState(IntPtr hwnd, bool isMinimized)
        {
            if (hwnd == IntPtr.Zero) return;
            long key = hwnd.ToInt64();
            if (isMinimized)
            {
                if (_recentlyMinimizedHwnds.Count > 256)
                {
                    _recentlyMinimizedHwnds.Clear();
                }
                _recentlyMinimizedHwnds.Add(key);
            }
            else
            {
                _recentlyMinimizedHwnds.Remove(key);
            }
        }

        private bool IsKnownUwpOrRecentlyMinimizedHwnd(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return false;
            long key = hwnd.ToInt64();
            return _knownUwpHwnds.Contains(key) || _recentlyMinimizedHwnds.Contains(key);
        }

        private static readonly HashSet<string> ShellExcludedClasses = new HashSet<string>(StringComparer.Ordinal)
        {
            "Progman",
            "WorkerW",
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "IME",
            "MSCTFIME UI",
            "NotifyIconOverflowWindow"
        };

        private static readonly HashSet<string> ShellPermanentSurfaceClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Progman",
            "WorkerW",
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd"
        };

        private static readonly HashSet<string> ShellTrayPopupClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "TopLevelWindowForOverflowXamlIsland",
            "NotifyIconOverflowWindow"
        };

        private static readonly HashSet<string> PopupMenuClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "#32768",
            "Microsoft.UI.Content.PopupWindowSiteBridge",
            "Xaml_WindowedPopupClass",
            "DropDown",
            "ComboLBox"
        };

        private static bool IsShellWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            string cls = NativeMethods.GetWindowClass(hwnd);
            if (string.IsNullOrEmpty(cls)) return false;
            if (ShellPermanentSurfaceClasses.Contains(cls) ||
                ShellTrayPopupClasses.Contains(cls) ||
                string.Equals(cls, "Shell_InputSwitchTopLevelWindow", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            if (string.Equals(cls, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase))
            {
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                if (pid != 0)
                {
                    string proc = GetProcessNameSafe((int)pid);
                    if (proc.IndexOf("ShellExperienceHost", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        proc.IndexOf("StartMenuExperienceHost", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        proc.IndexOf("SearchHost", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        private static bool IsShellTrayOrOverflowWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            string cls = NativeMethods.GetWindowClass(hwnd);
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "Shell_TrayWnd", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "Shell_SecondaryTrayWnd", StringComparison.OrdinalIgnoreCase) ||
                   ShellTrayPopupClasses.Contains(cls);
        }

        private static bool IsTransientMenuOrPopupWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            string cls = NativeMethods.GetWindowClass(hwnd);
            if (string.IsNullOrEmpty(cls)) return false;
            return PopupMenuClasses.Contains(cls) || ShellTrayPopupClasses.Contains(cls);
        }

        private static bool IsWin32TrackingMenuWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            return string.Equals(NativeMethods.GetWindowClass(hwnd), "#32768", StringComparison.Ordinal);
        }

        private static bool IsTopMostWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return false;
            int exStyle = NativeMethods.GetWindowLongW(hwnd, NativeMethods.GWL_EXSTYLE);
            return (exStyle & NativeMethods.WS_EX_TOPMOST) != 0;
        }

        private static readonly string[] BrowserProcessTokens = new string[]
        {
            "chrome", "msedge", "firefox", "brave", "opera", "vivaldi"
        };

        private static readonly string[] PdfViewerTokens = new string[]
        {
            "acro", "sumatra", "foxit", "pdf"
        };

        private static readonly string[] EditorTokens = new string[]
        {
            "code", "notepad", "sublime", "cursor", "devenv"
        };

        private static readonly string[] OfficeTokens = new string[]
        {
            "winword", "excel", "powerpnt", "soffice"
        };

        private static readonly string[] CommTokens = new string[]
        {
            "telegram", "whatsapp", "slack", "teams", "discord"
        };

        private static readonly string[] DocExtensions = new string[]
        {
            ".xml.p7m", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pdf", ".xml", ".p7m",
            ".sqlite", ".db", ".eml", ".ics", ".vcf", ".pptx", ".ppt", ".odt", ".ods",
            ".odp", ".rtf", ".txt", ".md", ".json", ".log", ".py", ".ts", ".tsx", ".js",
            ".jsx", ".html", ".htm"
        };

        private static readonly string[] AppTitleSuffixes = new string[]
        {
            "LibreOffice Writer",
            "LibreOffice Calc",
            "LibreOffice Impress",
            "LibreOffice Draw",
            "LibreOffice",
            "OpenOffice Writer",
            "OpenOffice Calc",
            "Microsoft Word",
            "Microsoft Excel",
            "Microsoft PowerPoint",
            "WPS Writer",
            "WPS Spreadsheets",
            "SumatraPDF",
            "Adobe Acrobat Reader DC",
            "Adobe Acrobat Reader",
            "Adobe Acrobat",
            "Adobe Reader",
            "Foxit PDF Reader",
            "Foxit Reader",
            "PDF-XChange Editor",
            "Nitro PDF",
            "Blocco note",
            "Notepad++",
            "Notepad",
            "WordPad",
            "Visual Studio Code",
            "VS Code",
            "Sublime Text",
            "Cursor",
            "Word",
            "Excel",
            "PowerPoint"
        };

        private static readonly HashSet<string> GenericUntitledNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "", "senza titolo", "untitled", "nuovo documento", "new document",
            "documento1", "document1", "cartel1", "book1", "foglio1", "sheet1",
            "presentazione1", "presentation1", "new tab", "nuova scheda"
        };

        public WorkerEngine()
        {
            List<Dictionary<string, object>> startupDeskErrors = new List<Dictionary<string, object>>();
            List<Dictionary<string, object>> startupDeskDiags = new List<Dictionary<string, object>>();
            _startupDesktopScope = new InteractiveDesktopScope(startupDeskErrors, startupDeskDiags, false);

            _dpiModeLabel = DpiHelper.EnsureDpiAwareness(out _dpiDiagnostics);
            if (string.Equals(Program.DpiAwarenessLevel, "per_monitor_v2", StringComparison.Ordinal) &&
                (string.IsNullOrEmpty(_dpiModeLabel) || _dpiModeLabel.IndexOf("v2", StringComparison.OrdinalIgnoreCase) < 0))
            {
                _dpiModeLabel = Program.DpiAwarenessLevel;
            }
            _dpiDiagnostics.AddRange(startupDeskErrors);
            _dpiDiagnostics.AddRange(startupDeskDiags);

            NativeMethods.CoInitializeEx(IntPtr.Zero, NativeMethods.COINIT_MULTITHREADED);

            Guid clsid8 = UiaCom.CLSID_CUIAutomation8;
            Guid iid2 = UiaCom.IID_IUIAutomation2;
            int hr = NativeMethods.CoCreateInstance(ref clsid8, IntPtr.Zero, NativeMethods.CLSCTX_INPROC_SERVER, ref iid2, out _uia2);
            InitSafetySystem();
            _comScriptEngine.SetPanicControl(new Func<bool>(IsPanicStopRequested), _stopEvent);

            _policyGuard = new PolicyGuard(null, new Func<string>(FindStopOverlayExecutable));
            try
            {
                _focusTelemetry = new FocusTelemetry();
                _comScriptEngine.SetFocusTelemetry(_focusTelemetry);
            }
            catch
            {
                _focusTelemetry = null;
            }

            if (hr == 0 && _uia2 != IntPtr.Zero)
            {
                _hasUia2 = true;
                UiaCom.SetAutoSetFocus(_uia2, 0);
            }
            else
            {
                Guid clsid1 = UiaCom.CLSID_CUIAutomation;
                Guid iid1 = UiaCom.IID_IUIAutomation;
                hr = NativeMethods.CoCreateInstance(ref clsid1, IntPtr.Zero, NativeMethods.CLSCTX_INPROC_SERVER, ref iid1, out _uia2);
                if (hr != 0 || _uia2 == IntPtr.Zero)
                {
                    throw new InvalidOperationException("CoCreateInstance for UIAutomation failed with HRESULT 0x" + hr.ToString("X8"));
                }
            }
        }


        // ====================================================================
        // 3-Level Panic / Stop Safety System (Overlay IPC + Tray + WH_KEYBOARD_LL)
        // ====================================================================
        public const string SHARED_MMF_NAME = "Local\\AntigravityComputerUseSharedState";
        public const string SHARED_STOP_EVENT_NAME = "Local\\AntigravityComputerUseStopEvent";
        public const string SHARED_STATE_EVENT_NAME = "Local\\AntigravityComputerUseStateEvent";
        public const int SHARED_MMF_SIZE = 256;
        public const int MMF_OFFSET_VISUAL_LEVEL = 28;
        public const int MMF_OFFSET_APP_LABEL_LEN = 32;
        public const int MMF_OFFSET_APP_LABEL_BYTES = 36;
        public const int MMF_APP_LABEL_MAX_BYTES = 96;
        // Free tail bytes 132..255 inside 256-byte MMF for Ghost Cursor & monotonic StopSeq IPC
        public const int MMF_OFFSET_GHOST_SEQ = 132;
        public const int MMF_OFFSET_GHOST_X = 136;
        public const int MMF_OFFSET_GHOST_Y = 140;
        public const int MMF_OFFSET_GHOST_KIND = 144;
        public const int MMF_OFFSET_GHOST_TICKS = 148;
        public const int MMF_OFFSET_STOP_SEQ = 156;
        public const int MMF_OFFSET_GHOST_HWND = 160;
        public const string DEFAULT_ACTIVE_APP_LABEL = "Programmi in uso AI";

        private int _ghostPulseSeq = 0;
        private int _lastGhostPulseX = int.MinValue;
        private int _lastGhostPulseY = int.MinValue;
        private long _lastGhostPulseTicks = 0;
        private readonly object _panicLatchLock = new object();
        private int _lastAcknowledgedStopSeq = 0;
        private volatile bool _panicLatchActive = false;
        private int _panicLatchReportedCount = 0;
        private DateTime _panicLatchLastActivityUtc = DateTime.MinValue;
        private const double PANIC_LATCH_COOLDOWN_SEC = 8.0;
        private const double PANIC_LATCH_OBSERVE_CLEAR_SEC = 3.0;
        private const double PANIC_LATCH_STALE_SEC = 60.0;
        private readonly object _syntheticPointerLock = new object();
        private IntPtr _syntheticTouchDevice = IntPtr.Zero;
        private IntPtr _syntheticPenDevice = IntPtr.Zero;
        private bool _syntheticTouchProbeFailed = false;
        private bool _syntheticPenProbeFailed = false;

        private static readonly Dictionary<string, string> KnownFriendlyAppNames = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            { "winword", "Word" },
            { "word", "Word" },
            { "powerpnt", "PowerPoint" },
            { "powerpoint", "PowerPoint" },
            { "excel", "Excel" },
            { "outlook", "Outlook" },
            { "olk", "Outlook" },
            { "msedge", "Edge" },
            { "edge", "Edge" },
            { "chrome", "Chrome" },
            { "acad", "AutoCAD" },
            { "soffice", "LibreOffice" },
            { "soffice.bin", "LibreOffice" },
            { "explorer", "Explorer" },
            { "whatsapp", "WhatsApp" },
            { "whatsapp.root", "WhatsApp" },
            { "telegram", "Telegram" },
            { "tg", "Telegram" },
            { "vscode", "VS Code" },
            { "code", "VS Code" },
            { "photoshop", "Photoshop" },
            { "illustrator", "Illustrator" },
            { "indesign", "InDesign" },
            { "acrobat", "Acrobat" },
            { "acrord32", "Acrobat" },
            { "notepad", "Notepad" },
            { "notepad++", "Notepad++" },
            { "mailto", "Email" },
            { "msteams", "Teams" },
            { "ms-teams", "Teams" },
            { "teams", "Teams" }
        };

        public volatile bool SuppressionEscHook = false;
        private volatile bool _isActiveMutation = false;
        private volatile bool _panicStopRequested = false;
        private string _panicStopSource = "";
        private CancellationTokenSource _panicCts = new CancellationTokenSource();
        private int _suppressBeginActiveOpDepth = 0;
        private int _activeOpDepth = 0;
        private readonly object _activeOpLock = new object();
        private System.Threading.Timer _activeOpHeartbeatTimer = null;
        private long _lastActivityHeartbeatTicks = 0;

        private MemoryMappedFile _sharedMmf = null;
        private MemoryMappedViewAccessor _sharedView = null;
        private EventWaitHandle _stopEvent = null;
        private EventWaitHandle _stateEvent = null;
        private volatile bool _panicHookInstalled = false;
        private Process _spawnedOverlayProc = null;

        private void InitSafetySystem()
        {
            try
            {
                _sharedMmf = MemoryMappedFile.CreateOrOpen(SHARED_MMF_NAME, SHARED_MMF_SIZE, MemoryMappedFileAccess.ReadWrite);
                _sharedView = _sharedMmf.CreateViewAccessor(0, SHARED_MMF_SIZE, MemoryMappedFileAccess.ReadWrite);
                _stopEvent = new EventWaitHandle(false, EventResetMode.ManualReset, SHARED_STOP_EVENT_NAME);
                _stateEvent = new EventWaitHandle(false, EventResetMode.AutoReset, SHARED_STATE_EVENT_NAME);

                _sharedView.Write(0, 0); // State = 0 (IDLE)
                _sharedView.Write(4, 0); // SuppressionEscHook = 0
                _sharedView.Write(8, 0); // StopRequested = 0
                _sharedView.Write(12, Process.GetCurrentProcess().Id); // WorkerPid
                _sharedView.Write(16, DateTime.UtcNow.Ticks);
                _sharedView.Write(24, 0); // KillWorkerRequested = 0
                _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0); // VisualLevel = 0 (Hidden)
                _sharedView.Write(MMF_OFFSET_APP_LABEL_LEN, 0); // ActiveAppLabelLen = 0 (Default)
                _sharedView.Write(MMF_OFFSET_GHOST_SEQ, 0);
                _sharedView.Write(MMF_OFFSET_GHOST_X, 0);
                _sharedView.Write(MMF_OFFSET_GHOST_Y, 0);
                _sharedView.Write(MMF_OFFSET_GHOST_KIND, 0);
                _sharedView.Write(MMF_OFFSET_GHOST_TICKS, 0L);
                _sharedView.Write(MMF_OFFSET_STOP_SEQ, 0);
                _sharedView.Write(MMF_OFFSET_GHOST_HWND, 0L);
            }
            catch
            {
            }

            try
            {
                InputLockGuard.Initialize(
                    new Func<bool>(IsActiveMutationForHook),
                    new Func<bool>(IsEscSuppressedForHook),
                    new Action<string>(TriggerPanicStop));
                InputLockGuard.WaitForHookReady(150);
                _panicHookInstalled = InputLockGuard.IsKeyboardHookInstalled;
            }
            catch
            {
                _panicHookInstalled = false;
            }
        }

        private bool IsActiveMutationForHook()
        {
            return _isActiveMutation;
        }

        private bool IsEscSuppressedForHook()
        {
            return SuppressionEscHook || ReadSharedSuppressionEsc();
        }

        public IDisposable EnterPhysicalControlScope(int watchdogMs = 4500)
        {
            return InputLockGuard.EnterScope(watchdogMs);
        }

        public void HeartbeatPhysicalScope(int watchdogMs = 4500)
        {
            _lastActivityHeartbeatTicks = DateTime.UtcNow.Ticks;
            if (InputLockGuard.IsPhysicalLockActive)
            {
                InputLockGuard.RefreshWatchdog(watchdogMs);
            }
        }

        private bool ReadSharedSuppressionEsc()
        {
            try
            {
                if (_sharedView != null)
                {
                    return _sharedView.ReadInt32(4) != 0;
                }
            }
            catch
            {
            }
            return false;
        }

        public void SetSuppressionEscHook(bool suppress)
        {
            SuppressionEscHook = suppress;
            try
            {
                if (_sharedView != null)
                {
                    _sharedView.Write(4, suppress ? 1 : 0);
                }
            }
            catch
            {
            }
        }

        internal static IntPtr ResolveGhostRootHwnd(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return IntPtr.Zero;
            IntPtr root = NativeMethods.GetAncestor(hwnd, NativeMethods.GA_ROOT);
            return root != IntPtr.Zero ? root : hwnd;
        }

        internal static bool IsGhostTargetPointVisible(IntPtr targetHwnd, int screenX, int screenY, out IntPtr resolvedRootHwnd)
        {
            resolvedRootHwnd = ResolveGhostRootHwnd(targetHwnd);
            if (resolvedRootHwnd == IntPtr.Zero) return false;
            if (!NativeMethods.IsWindowVisible(resolvedRootHwnd) ||
                NativeMethods.IsIconic(resolvedRootHwnd) ||
                NativeMethods.IsWindowCloaked(resolvedRootHwnd))
            {
                return false;
            }

            NativeMethods.RECT rc;
            if (!NativeMethods.GetWindowRect(resolvedRootHwnd, out rc)) return false;
            if (screenX < rc.Left || screenX >= rc.Right || screenY < rc.Top || screenY >= rc.Bottom)
            {
                return false;
            }

            NativeMethods.POINT pt = new NativeMethods.POINT();
            pt.X = screenX;
            pt.Y = screenY;
            IntPtr hit = NativeMethods.WindowFromPoint(pt);
            if (hit == IntPtr.Zero) return false;

            IntPtr hitRoot = ResolveGhostRootHwnd(hit);
            if (hit == resolvedRootHwnd || hitRoot == resolvedRootHwnd)
            {
                return true;
            }
            if (hitRoot != IntPtr.Zero && NativeMethods.GetWindow(hitRoot, NativeMethods.GW_OWNER) == resolvedRootHwnd)
            {
                return true;
            }
            return false;
        }

        internal void EmitGhostCursorPulse(IntPtr targetHwnd, int screenX, int screenY, int kind)
        {
            if (_sharedView == null) return;
            try
            {
                string envGhost = Environment.GetEnvironmentVariable("COMPUTER_USE_GHOST_CURSOR");
                string envOverlay = Environment.GetEnvironmentVariable("COMPUTER_USE_OVERLAY");
                if (string.Equals(envGhost, "0", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(envOverlay, "0", StringComparison.OrdinalIgnoreCase))
                {
                    return;
                }
                IntPtr rootHwnd;
                if (!IsGhostTargetPointVisible(targetHwnd, screenX, screenY, out rootHwnd))
                {
                    return;
                }
                long nowTicks = DateTime.UtcNow.Ticks;
                if (Math.Abs(screenX - _lastGhostPulseX) <= 2 &&
                    Math.Abs(screenY - _lastGhostPulseY) <= 2 &&
                    (nowTicks - _lastGhostPulseTicks) < 25L * TimeSpan.TicksPerMillisecond)
                {
                    return;
                }
                _lastGhostPulseX = screenX;
                _lastGhostPulseY = screenY;
                _lastGhostPulseTicks = nowTicks;

                int seq = Interlocked.Increment(ref _ghostPulseSeq);
                _sharedView.Write(MMF_OFFSET_GHOST_X, screenX);
                _sharedView.Write(MMF_OFFSET_GHOST_Y, screenY);
                _sharedView.Write(MMF_OFFSET_GHOST_KIND, kind);
                _sharedView.Write(MMF_OFFSET_GHOST_TICKS, nowTicks);
                _sharedView.Write(MMF_OFFSET_GHOST_HWND, rootHwnd.ToInt64());
                _sharedView.Write(MMF_OFFSET_GHOST_SEQ, seq);
                if (_stateEvent != null)
                {
                    _stateEvent.Set();
                }
            }
            catch
            {
            }
        }

        internal bool TryGetElementScreenCenter(IntPtr el, IntPtr fallbackHwnd, out int cx, out int cy)
        {
            cx = 0;
            cy = 0;
            try
            {
                if (el != IntPtr.Zero)
                {
                    NativeMethods.RECT rc = UiaCom.GetElementBounds(el);
                    if (rc.Right > rc.Left && rc.Bottom > rc.Top)
                    {
                        cx = (rc.Left + rc.Right) / 2;
                        cy = (rc.Top + rc.Bottom) / 2;
                        return true;
                    }
                }
                if (fallbackHwnd != IntPtr.Zero && NativeMethods.IsWindow(fallbackHwnd))
                {
                    NativeMethods.RECT wrc;
                    if (NativeMethods.GetWindowRect(fallbackHwnd, out wrc) && wrc.Right > wrc.Left && wrc.Bottom > wrc.Top)
                    {
                        cx = (wrc.Left + wrc.Right) / 2;
                        cy = (wrc.Top + wrc.Bottom) / 2;
                        return true;
                    }
                }
            }
            catch
            {
            }
            return false;
        }

        internal void EmitGhostCursorForElement(IntPtr el, IntPtr fallbackHwnd, int kind)
        {
            int cx, cy;
            if (TryGetElementScreenCenter(el, fallbackHwnd, out cx, out cy))
            {
                IntPtr targetHwnd = fallbackHwnd != IntPtr.Zero ? fallbackHwnd : ResolveTopLevelHwndForModalCheck(el);
                EmitGhostCursorPulse(targetHwnd, cx, cy, kind);
            }
        }

        internal IntPtr EnsureSyntheticPointerDevice(bool preferPen)
        {
            lock (_syntheticPointerLock)
            {
                if (preferPen)
                {
                    if (_syntheticPenDevice != IntPtr.Zero) return _syntheticPenDevice;
                    if (_syntheticPenProbeFailed) return IntPtr.Zero;
                    try
                    {
                        _syntheticPenDevice = NativeMethods.CreateSyntheticPointerDevice(
                            NativeMethods.PT_PEN, 1u, NativeMethods.POINTER_FEEDBACK_NONE);
                        if (_syntheticPenDevice == IntPtr.Zero) _syntheticPenProbeFailed = true;
                        return _syntheticPenDevice;
                    }
                    catch
                    {
                        _syntheticPenProbeFailed = true;
                        return IntPtr.Zero;
                    }
                }
                else
                {
                    if (_syntheticTouchDevice != IntPtr.Zero) return _syntheticTouchDevice;
                    if (_syntheticTouchProbeFailed) return IntPtr.Zero;
                    try
                    {
                        _syntheticTouchDevice = NativeMethods.CreateSyntheticPointerDevice(
                            NativeMethods.PT_TOUCH, 1u, NativeMethods.POINTER_FEEDBACK_NONE);
                        if (_syntheticTouchDevice == IntPtr.Zero) _syntheticTouchProbeFailed = true;
                        return _syntheticTouchDevice;
                    }
                    catch
                    {
                        _syntheticTouchProbeFailed = true;
                        return IntPtr.Zero;
                    }
                }
            }
        }

        private void DisposeSyntheticPointerDevices()
        {
            lock (_syntheticPointerLock)
            {
                if (_syntheticTouchDevice != IntPtr.Zero)
                {
                    try { NativeMethods.DestroySyntheticPointerDevice(_syntheticTouchDevice); } catch { }
                    _syntheticTouchDevice = IntPtr.Zero;
                }
                if (_syntheticPenDevice != IntPtr.Zero)
                {
                    try { NativeMethods.DestroySyntheticPointerDevice(_syntheticPenDevice); } catch { }
                    _syntheticPenDevice = IntPtr.Zero;
                }
            }
        }

        private string FindStopOverlayExecutable()
        {
            try
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string candidate1 = Path.Combine(baseDir, "StopOverlay.exe");
                if (File.Exists(candidate1)) return candidate1;

                string parentBin = Path.GetDirectoryName(baseDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                if (!string.IsNullOrEmpty(parentBin))
                {
                    string candidate2 = Path.Combine(parentBin, "prebuilt", "StopOverlay.exe");
                    if (File.Exists(candidate2)) return candidate2;
                    string candidate3 = Path.Combine(parentBin, "cache", "StopOverlay.exe");
                    if (File.Exists(candidate3)) return candidate3;
                }
            }
            catch
            {
            }
            return null;
        }

        private void EnsureOverlayStartedIfEnabled(Dictionary<string, object> p)
        {
            try
            {
                string envOverlay = Environment.GetEnvironmentVariable("COMPUTER_USE_OVERLAY");
                bool forceShow = GetBoolParam(p, "show_overlay", false);
                if (!forceShow && string.Equals(envOverlay, "0", StringComparison.OrdinalIgnoreCase))
                {
                    return;
                }
                if (_spawnedOverlayProc != null && !_spawnedOverlayProc.HasExited)
                {
                    return;
                }
                Process[] existing = Process.GetProcessesByName("StopOverlay");
                if (existing != null && existing.Length > 0)
                {
                    return;
                }
                string exePath = FindStopOverlayExecutable();
                if (!string.IsNullOrEmpty(exePath) && File.Exists(exePath))
                {
                    ProcessStartInfo psi = new ProcessStartInfo();
                    psi.FileName = exePath;
                    psi.Arguments = "--worker-pid " + Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture);
                    psi.UseShellExecute = true;
                    psi.CreateNoWindow = true;
                    psi.WindowStyle = ProcessWindowStyle.Hidden;
                    _spawnedOverlayProc = Process.Start(psi);
                }
            }
            catch
            {
            }
        }

        private void OnActiveOpHeartbeatTick(object state)
        {
            if (_activeOpDepth <= 0)
            {
                return;
            }
            long nowTicks = DateTime.UtcNow.Ticks;
            _lastActivityHeartbeatTicks = nowTicks;
            try
            {
                if (_sharedView != null)
                {
                    _sharedView.Write(16, nowTicks);
                }
            }
            catch
            {
            }
        }

        private static string FormatFriendlyAppName(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            string s = raw.Trim().Trim('"', '\'');
            if (s.Length == 0) return null;

            // Strip path segments if a full/relative executable path was supplied
            if (s.IndexOf('\\') >= 0 || s.IndexOf('/') >= 0)
            {
                try
                {
                    string fn = Path.GetFileName(s);
                    if (!string.IsNullOrEmpty(fn)) s = fn;
                }
                catch
                {
                }
            }

            if (s.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            {
                s = s.Substring(0, s.Length - 4);
            }
            s = s.Trim(' ', '\t', '\r', '\n', '"', '\'', '.', '-', '_');
            if (s.Length == 0 || s.StartsWith("<", StringComparison.Ordinal)) return null;

            string mapped;
            if (KnownFriendlyAppNames.TryGetValue(s, out mapped))
            {
                s = mapped;
            }
            else
            {
                // Apply clean TitleCase while preserving intentional mixed-case product names (e.g. SumatraPDF)
                bool hasLower = false;
                bool hasUpper = false;
                for (int i = 0; i < s.Length; i++)
                {
                    if (char.IsLower(s[i])) hasLower = true;
                    else if (char.IsUpper(s[i])) hasUpper = true;
                }

                if (hasLower && hasUpper && s.IndexOf('_') < 0 && s.IndexOf('-') < 0)
                {
                    s = char.ToUpperInvariant(s[0]) + (s.Length > 1 ? s.Substring(1) : "");
                }
                else
                {
                    StringBuilder sb = new StringBuilder(s.Length);
                    bool nextUpper = true;
                    for (int i = 0; i < s.Length; i++)
                    {
                        char ch = s[i];
                        if (ch == '_' || ch == '-' || char.IsWhiteSpace(ch))
                        {
                            if (sb.Length > 0 && sb[sb.Length - 1] != ' ')
                            {
                                sb.Append(' ');
                            }
                            nextUpper = true;
                        }
                        else if (char.IsLetterOrDigit(ch) || ch == '+' || ch == '.')
                        {
                            sb.Append(nextUpper ? char.ToUpperInvariant(ch) : char.ToLowerInvariant(ch));
                            nextUpper = false;
                        }
                    }
                    s = sb.ToString().Trim();
                }
            }

            if (s.Length == 0) return null;
            if (s.Length > 20)
            {
                s = s.Substring(0, 19).TrimEnd() + "\u2026";
            }
            return s;
        }

        private static string BuildOverlayAppLabel(string rawAppOrProcess)
        {
            string friendly = FormatFriendlyAppName(rawAppOrProcess);
            if (string.IsNullOrEmpty(friendly))
            {
                return DEFAULT_ACTIVE_APP_LABEL;
            }
            return friendly + " in uso AI";
        }

        private static string ExtractExeNameFromCommand(string rawCommand)
        {
            if (string.IsNullOrWhiteSpace(rawCommand)) return null;
            string cmd = rawCommand.Trim();
            string token = "";
            if (cmd.StartsWith("\"", StringComparison.Ordinal))
            {
                int endQuote = cmd.IndexOf('"', 1);
                token = endQuote > 1 ? cmd.Substring(1, endQuote - 1).Trim() : cmd.Trim('"');
            }
            else
            {
                int exeIdx = cmd.IndexOf(".exe", StringComparison.OrdinalIgnoreCase);
                if (exeIdx > 0)
                {
                    token = cmd.Substring(0, exeIdx + 4).Trim();
                }
                else
                {
                    int spIdx = cmd.IndexOf(' ');
                    token = spIdx > 0 ? cmd.Substring(0, spIdx).Trim() : cmd;
                }
            }
            if (string.IsNullOrEmpty(token)) return null;
            try
            {
                return Path.GetFileNameWithoutExtension(token);
            }
            catch
            {
                return token;
            }
        }

        private static string ResolveProcessNameFromHwnd(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return null;
            try
            {
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                if (pid == 0) return null;
                string exePath = NativeMethods.QueryProcessExePath(pid);
                if (!string.IsNullOrEmpty(exePath))
                {
                    return Path.GetFileNameWithoutExtension(exePath);
                }
                return GetProcessNameSafe((int)pid);
            }
            catch
            {
                return null;
            }
        }

        private static IntPtr ExtractHwndCandidateFromDict(Dictionary<string, object> p)
        {
            if (p == null) return IntPtr.Zero;
            string[] keys = new string[] { "hwnd", "target_hwnd", "window_hwnd" };
            for (int i = 0; i < keys.Length; i++)
            {
                object val;
                if (p.TryGetValue(keys[i], out val) && val != null)
                {
                    IntPtr h = ParseHwndValue(val);
                    if (h != IntPtr.Zero) return h;
                }
            }
            return IntPtr.Zero;
        }

        private string ResolveActiveAppLabel(Dictionary<string, object> p)
        {
            if (p == null) return DEFAULT_ACTIVE_APP_LABEL;

            // (a) Resolve from explicit hwnd / target_hwnd / window_hwnd or ref_id or batch steps
            IntPtr hwnd = ExtractHwndCandidateFromDict(p);
            if (hwnd == IntPtr.Zero)
            {
                string refId = GetStringParam(p, "ref_id", "");
                if (!string.IsNullOrEmpty(refId))
                {
                    CachedElementEntry entry;
                    if (_refLookup.TryGetValue(refId, out entry) && entry != null && entry.WindowHwnd != IntPtr.Zero)
                    {
                        hwnd = entry.WindowHwnd;
                    }
                }
            }
            if (hwnd != IntPtr.Zero)
            {
                string proc = ResolveProcessNameFromHwnd(hwnd);
                if (!string.IsNullOrEmpty(proc))
                {
                    return BuildOverlayAppLabel(proc);
                }
            }

            // Scan batch steps for first hwnd / ref_id / launch command
            object stepsObj;
            if (p.TryGetValue("steps", out stepsObj) && stepsObj != null)
            {
                ArrayList steps = AsArrayList(stepsObj);
                if (steps != null)
                {
                    for (int i = 0; i < steps.Count; i++)
                    {
                        Dictionary<string, object> st = AsStringDict(steps[i]);
                        if (st == null) continue;
                        IntPtr stHwnd = ExtractHwndCandidateFromDict(st);
                        if (stHwnd == IntPtr.Zero)
                        {
                            string stRef = GetStringParam(st, "ref_id", "");
                            if (!string.IsNullOrEmpty(stRef))
                            {
                                CachedElementEntry stEntry;
                                if (_refLookup.TryGetValue(stRef, out stEntry) && stEntry != null && stEntry.WindowHwnd != IntPtr.Zero)
                                {
                                    stHwnd = stEntry.WindowHwnd;
                                }
                            }
                        }
                        if (stHwnd != IntPtr.Zero)
                        {
                            string stProc = ResolveProcessNameFromHwnd(stHwnd);
                            if (!string.IsNullOrEmpty(stProc))
                            {
                                return BuildOverlayAppLabel(stProc);
                            }
                        }
                        string stCmd = GetStringParam(st, "command", "");
                        if (!string.IsNullOrEmpty(stCmd))
                        {
                            string stExe = ExtractExeNameFromCommand(stCmd);
                            if (!string.IsNullOrEmpty(stExe))
                            {
                                return BuildOverlayAppLabel(stExe);
                            }
                        }
                    }
                }
            }

            // (b) Resolve from launch_app command
            string launchCmd = GetStringParam(p, "command", "");
            if (!string.IsNullOrEmpty(launchCmd))
            {
                string exeName = ExtractExeNameFromCommand(launchCmd);
                if (!string.IsNullOrEmpty(exeName))
                {
                    return BuildOverlayAppLabel(exeName);
                }
            }

            // (c) Resolve from cu_script parameters (app / prog_id / inline code / deeplink)
            string scriptApp = GetStringParam(p, "app", "");
            if (!string.IsNullOrEmpty(scriptApp))
            {
                return BuildOverlayAppLabel(scriptApp);
            }

            string progId = GetStringParam(p, "prog_id", "");
            if (string.IsNullOrEmpty(progId))
            {
                string code = GetStringParam(p, "code", GetStringParam(p, "script", ""));
                if (!string.IsNullOrEmpty(code))
                {
                    progId = ComScriptEngine.ExtractInlineProgIdFromScript(code);
                }
            }
            if (!string.IsNullOrEmpty(progId))
            {
                string exeHint = ComScriptEngine.ResolveLaunchExeHintForProgId(progId);
                if (!string.IsNullOrEmpty(exeHint) && !exeHint.StartsWith("<", StringComparison.Ordinal))
                {
                    return BuildOverlayAppLabel(exeHint);
                }
            }

            string mode = GetStringParam(p, "mode", "").Trim().ToLowerInvariant();
            if (mode == "deeplink")
            {
                string uri = GetStringParam(p, "url", GetStringParam(p, "uri", GetStringParam(p, "target", "")));
                if (!string.IsNullOrEmpty(uri))
                {
                    int colonIdx = uri.IndexOf(':');
                    if (colonIdx > 0)
                    {
                        string scheme = uri.Substring(0, colonIdx).Trim();
                        if (!string.IsNullOrEmpty(scheme) &&
                            !string.Equals(scheme, "http", StringComparison.OrdinalIgnoreCase) &&
                            !string.Equals(scheme, "https", StringComparison.OrdinalIgnoreCase))
                        {
                            return BuildOverlayAppLabel(scheme);
                        }
                    }
                }
            }

            // (d) Resolve from shell_target
            string shellTarget = GetStringParam(p, "shell_target", "");
            if (!string.IsNullOrEmpty(shellTarget))
            {
                return BuildOverlayAppLabel("Windows");
            }

            // (e) Generic fallback
            return DEFAULT_ACTIVE_APP_LABEL;
        }

        private void WriteActiveAppLabelToMmf(string label)
        {
            if (_sharedView == null) return;
            try
            {
                if (string.IsNullOrWhiteSpace(label))
                {
                    _sharedView.Write(MMF_OFFSET_APP_LABEL_LEN, 0);
                    return;
                }

                string safe = label.Trim();
                byte[] utf8 = Encoding.UTF8.GetBytes(safe);
                while (utf8.Length > MMF_APP_LABEL_MAX_BYTES && safe.Length > 1)
                {
                    safe = safe.Substring(0, safe.Length - 1);
                    utf8 = Encoding.UTF8.GetBytes(safe);
                }

                int len = Math.Min(utf8.Length, MMF_APP_LABEL_MAX_BYTES);
                if (len > 0)
                {
                    _sharedView.WriteArray<byte>(MMF_OFFSET_APP_LABEL_BYTES, utf8, 0, len);
                }
                _sharedView.Write(MMF_OFFSET_APP_LABEL_LEN, len);
            }
            catch
            {
            }
        }

        public void UpdateActiveAppLabel(string rawProcessOrAppName)
        {
            if (string.IsNullOrWhiteSpace(rawProcessOrAppName)) return;
            string label = BuildOverlayAppLabel(rawProcessOrAppName);
            if (string.Equals(label, DEFAULT_ACTIVE_APP_LABEL, StringComparison.Ordinal)) return;
            lock (_activeOpLock)
            {
                if (_activeOpDepth <= 0) return;
                WriteActiveAppLabelToMmf(label);
            }
            try
            {
                if (_stateEvent != null) _stateEvent.Set();
            }
            catch
            {
            }
        }

        public void BeginActiveOperation(Dictionary<string, object> p)
        {
            if (_suppressBeginActiveOpDepth > 0)
            {
                return;
            }

            string resolvedLabel = ResolveActiveAppLabel(p);
            bool isSpecificLabel = !string.Equals(resolvedLabel, DEFAULT_ACTIVE_APP_LABEL, StringComparison.Ordinal);

            bool isOuter = false;
            lock (_activeOpLock)
            {
                _activeOpDepth++;
                isOuter = (_activeOpDepth == 1);
                if (isOuter)
                {
                    if (_activeOpHeartbeatTimer == null)
                    {
                        _activeOpHeartbeatTimer = new System.Threading.Timer(new TimerCallback(OnActiveOpHeartbeatTick), null, 2000, 2000);
                    }
                    else
                    {
                        try { _activeOpHeartbeatTimer.Change(2000, 2000); } catch { }
                    }
                }
            }

            if (isOuter)
            {
                PollExternalStopIntoLatch();
                if (_panicLatchActive)
                {
                    _panicStopRequested = true;
                    return;
                }

                _panicStopRequested = false;
                _panicStopSource = "";
                if (_panicCts == null || _panicCts.IsCancellationRequested)
                {
                    if (_panicCts != null)
                    {
                        try { _panicCts.Dispose(); } catch { }
                    }
                    _panicCts = new CancellationTokenSource();
                }
            }

            long nowTicks = DateTime.UtcNow.Ticks;
            _lastActivityHeartbeatTicks = nowTicks;
            int level = InputLockGuard.IsPhysicalLockActive ? 2 : 1;

            try
            {
                if (isOuter && _stopEvent != null) _stopEvent.Reset();
                if (_sharedView != null)
                {
                    if (isOuter) _sharedView.Write(8, 0);
                    if (isOuter || isSpecificLabel)
                    {
                        WriteActiveAppLabelToMmf(resolvedLabel);
                    }
                    _sharedView.Write(0, 1); // State = 1 (ACTIVE)
                    _sharedView.Write(16, nowTicks);
                    _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, level);
                }
                if (_stateEvent != null) _stateEvent.Set();
            }
            catch
            {
            }

            _isActiveMutation = true;
            EnsureOverlayStartedIfEnabled(p);

            if (GetBoolParam(p, "simulate_panic_stop", false))
            {
                TriggerPanicStop("SIMULATED_PANIC_STOP");
            }
        }

        public void EndActiveOperation()
        {
            if (_suppressBeginActiveOpDepth > 0)
            {
                return;
            }

            bool isOuterEnd = false;
            lock (_activeOpLock)
            {
                if (_activeOpDepth > 0)
                {
                    _activeOpDepth--;
                }
                isOuterEnd = (_activeOpDepth == 0);
                if (isOuterEnd && _activeOpHeartbeatTimer != null)
                {
                    try { _activeOpHeartbeatTimer.Change(Timeout.Infinite, Timeout.Infinite); } catch { }
                }
            }

            if (!isOuterEnd)
            {
                return;
            }

            _isActiveMutation = false;

            long nowTicks = DateTime.UtcNow.Ticks;
            _lastActivityHeartbeatTicks = nowTicks;

            try
            {
                if (_sharedView != null)
                {
                    WriteActiveAppLabelToMmf(null);
                    if (_panicStopRequested)
                    {
                        _sharedView.Write(0, 2); // State = 2 (STOPPED)
                        _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                        _sharedView.Write(16, nowTicks);
                        _sharedView.Write(8, 0);
                    }
                    else
                    {
                        // Keep State = 1 & VisualLevel >= 1 until StopOverlay inactivity auto-hide
                        _sharedView.Write(0, 1);
                        _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, InputLockGuard.IsPhysicalLockActive ? 2 : 1);
                        _sharedView.Write(16, nowTicks);
                    }
                }
                if (_stopEvent != null && _panicStopRequested)
                {
                    _stopEvent.Reset();
                }
                if (_stateEvent != null) _stateEvent.Set();
            }
            catch
            {
            }
        }

        private static bool IsSyntheticPanicSource(string source)
        {
            return string.Equals(source, "SIMULATED_PANIC_STOP", StringComparison.Ordinal) ||
                   string.Equals(source, "STEP_LIMIT_PANIC_TEST", StringComparison.Ordinal);
        }

        private void ClearPanicLatch()
        {
            lock (_panicLatchLock)
            {
                _panicLatchActive = false;
                _panicLatchReportedCount = 0;
                _panicLatchLastActivityUtc = DateTime.MinValue;
            }
            _panicStopRequested = false;
            _panicStopSource = "";
        }

        private bool PollExternalStopIntoLatch()
        {
            try
            {
                int stopReq = 0;
                int stopSeq = 0;
                if (_sharedView != null)
                {
                    if (_sharedView.ReadInt32(24) != 0)
                    {
                        Environment.Exit(1);
                    }
                    stopReq = _sharedView.ReadInt32(8);
                    stopSeq = _sharedView.ReadInt32(MMF_OFFSET_STOP_SEQ);
                }
                bool evtSet = (_stopEvent != null && _stopEvent.WaitOne(0));
                if (stopReq != 0 || evtSet || stopSeq > _lastAcknowledgedStopSeq)
                {
                    lock (_panicLatchLock)
                    {
                        if (stopSeq > _lastAcknowledgedStopSeq)
                        {
                            _lastAcknowledgedStopSeq = stopSeq;
                        }
                        _panicStopRequested = true;
                        _panicLatchActive = true;
                        _panicLatchReportedCount = 0;
                        _panicLatchLastActivityUtc = DateTime.UtcNow;
                        if (string.IsNullOrEmpty(_panicStopSource))
                        {
                            _panicStopSource = (stopReq != 0 || stopSeq > 0) ? "STOP_OVERLAY_IPC" : "STOP_EVENT_SIGNAL";
                        }
                    }
                    InputLockGuard.ForceReleaseOnPanicStop();
                    try
                    {
                        if (_panicCts != null && !_panicCts.IsCancellationRequested)
                        {
                            _panicCts.Cancel();
                        }
                    }
                    catch
                    {
                    }
                    try
                    {
                        if (_sharedView != null)
                        {
                            _sharedView.Write(8, 0);
                            _sharedView.Write(0, 2);
                            _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                        }
                        if (_stopEvent != null) _stopEvent.Reset();
                    }
                    catch
                    {
                    }
                    return true;
                }
            }
            catch
            {
            }
            return false;
        }

        private Dictionary<string, object> CheckPanicGateBeforeCommand(string command, Dictionary<string, object> p)
        {
            PollExternalStopIntoLatch();

            bool isReadOnlyObserve = (command == "cu_observe" || command == "observe" ||
                                      command == "cu_list_windows" || command == "bg_list_windows" ||
                                      command == "cu_status" || command == "bg_status");

            bool shouldBlock = false;
            lock (_panicLatchLock)
            {
                if (!_panicLatchActive)
                {
                    return null;
                }

                double elapsedSec = (DateTime.UtcNow - _panicLatchLastActivityUtc).TotalSeconds;
                if (_panicLatchReportedCount == 0)
                {
                    if (elapsedSec > PANIC_LATCH_STALE_SEC)
                    {
                        _panicLatchActive = false;
                        _panicLatchReportedCount = 0;
                        _panicLatchLastActivityUtc = DateTime.MinValue;
                        _panicStopRequested = false;
                        _panicStopSource = "";
                        return null;
                    }
                    if (isReadOnlyObserve)
                    {
                        return null;
                    }
                    _panicLatchReportedCount++;
                    _panicLatchLastActivityUtc = DateTime.UtcNow;
                    shouldBlock = true;
                }
                else
                {
                    if (elapsedSec >= PANIC_LATCH_COOLDOWN_SEC)
                    {
                        _panicLatchActive = false;
                        _panicLatchReportedCount = 0;
                        _panicLatchLastActivityUtc = DateTime.MinValue;
                        _panicStopRequested = false;
                        _panicStopSource = "";
                        return null;
                    }
                    if (isReadOnlyObserve)
                    {
                        if (elapsedSec >= PANIC_LATCH_OBSERVE_CLEAR_SEC)
                        {
                            _panicLatchActive = false;
                            _panicLatchReportedCount = 0;
                            _panicLatchLastActivityUtc = DateTime.MinValue;
                            _panicStopRequested = false;
                            _panicStopSource = "";
                        }
                        return null;
                    }
                    _panicLatchReportedCount++;
                    _panicLatchLastActivityUtc = DateTime.UtcNow;
                    shouldBlock = true;
                }
            }

            if (shouldBlock)
            {
                return BuildAbortedResponse(command, ResolveWindowHwnd(p), null, 0);
            }
            return null;
        }

        public void TriggerPanicStop(string source)
        {
            string effectiveSource = !string.IsNullOrEmpty(source) ? source : "PANIC_STOP";
            _panicStopRequested = true;
            _panicStopSource = effectiveSource;
            bool isSynthetic = IsSyntheticPanicSource(effectiveSource);
            InputLockGuard.ForceReleaseOnPanicStop();
            try
            {
                if (_sharedView != null)
                {
                    if (!isSynthetic)
                    {
                        int nextSeq = _sharedView.ReadInt32(MMF_OFFSET_STOP_SEQ) + 1;
                        _sharedView.Write(MMF_OFFSET_STOP_SEQ, nextSeq);
                        lock (_panicLatchLock)
                        {
                            if (nextSeq > _lastAcknowledgedStopSeq)
                            {
                                _lastAcknowledgedStopSeq = nextSeq;
                            }
                            _panicLatchActive = true;
                            _panicLatchLastActivityUtc = DateTime.UtcNow;
                            if (_panicLatchReportedCount < 1)
                            {
                                _panicLatchReportedCount = 1;
                            }
                        }
                    }
                    _sharedView.Write(8, 1);
                    _sharedView.Write(0, 2);
                    _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                }
                else if (!isSynthetic)
                {
                    lock (_panicLatchLock)
                    {
                        _panicLatchActive = true;
                        _panicLatchLastActivityUtc = DateTime.UtcNow;
                        if (_panicLatchReportedCount < 1)
                        {
                            _panicLatchReportedCount = 1;
                        }
                    }
                }
                if (_stopEvent != null) _stopEvent.Set();
                if (_stateEvent != null) _stateEvent.Set();
            }
            catch
            {
            }
            try
            {
                if (_panicCts != null && !_panicCts.IsCancellationRequested)
                {
                    _panicCts.Cancel();
                }
            }
            catch
            {
            }
        }

        public bool IsPanicStopRequested()
        {
            if (_panicStopRequested) return true;
            if (_panicCts != null && _panicCts.IsCancellationRequested)
            {
                _panicStopRequested = true;
                return true;
            }
            if (_isActiveMutation)
            {
                long nowTicks = DateTime.UtcNow.Ticks;
                if (nowTicks - _lastActivityHeartbeatTicks >= 3L * TimeSpan.TicksPerSecond)
                {
                    _lastActivityHeartbeatTicks = nowTicks;
                    try
                    {
                        if (_sharedView != null)
                        {
                            _sharedView.Write(16, nowTicks);
                        }
                    }
                    catch
                    {
                    }
                }
            }
            if (PollExternalStopIntoLatch())
            {
                return true;
            }
            return false;
        }

        private Dictionary<string, object> BuildAbortedResponse(
            string actionOrCommand,
            IntPtr targetWindowHwnd,
            FocusTelemetryState before,
            long elapsedMs)
        {
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            res["error_code"] = "PANIC_STOP_ABORTED";
            res["status"] = "aborted";
            res["stopped_by_user"] = true;
            res["cancelled"] = true;
            res["reason"] = "PANIC_STOP_TRIGGERED";
            if (!string.IsNullOrEmpty(_panicStopSource))
            {
                res["panic_source"] = _panicStopSource;
            }
            if (!string.IsNullOrEmpty(actionOrCommand))
            {
                res["action"] = actionOrCommand;
            }
            res["error"] = "Automation aborted immediately by Panic/Stop safety system (" + (_panicStopSource ?? "PANIC_STOP") + ").";
            res["recovery_hint"] = "STOP IMMEDIATO: l'utente ha premuto ARRESTA / ESC. NON eseguire altre chiamate computer-use, NON chiudere finestre e NON riprovare. Rispondi subito all'utente confermando l'arresto e attendi nuove istruzioni.";
            if (_panicLatchActive)
            {
                res["panic_latched"] = true;
            }
            if (targetWindowHwnd != IntPtr.Zero)
            {
                res["hwnd"] = FormatHwnd(targetWindowHwnd);
            }
            if (before != null)
            {
                AttachAntiHallucinationTelemetry(res, "PanicStop_Aborted", elapsedMs, targetWindowHwnd, before);
            }
            else
            {
                res["duration_ms"] = elapsedMs;
                res["focus_stolen"] = false;
            }
            return res;
        }

        private void EnsureZeroFocusMode()
        {
            if (_hasUia2 && _uia2 != IntPtr.Zero)
            {
                int current = UiaCom.GetAutoSetFocus(_uia2);
                if (current != 0)
                {
                    UiaCom.SetAutoSetFocus(_uia2, 0);
                }
            }
        }

        private static bool IsSupportedOperationalCommand(string command)
        {
            switch (command)
            {
                case "cu_observe":
                case "observe":
                case "cu_list_windows":
                case "bg_list_windows":
                case "cu_inspect":
                case "inspect":
                case "cu_snapshot":
                case "bg_snapshot":
                case "cu_find":
                case "bg_find":
                case "cu_action":
                case "bg_action":
                case "action":
                case "cu_watch":
                case "watch":
                case "cu_read_fast":
                case "read_fast":
                case "cu_watch_react":
                case "watch_react":
                case "cu_grid_get":
                case "bg_grid_get":
                case "cu_batch":
                case "bg_batch":
                case "batch":
                case "cu_run":
                case "run":
                case "cu_ocr_window":
                case "bg_ocr_window":
                case "cu_screenshot":
                case "bg_screenshot":
                case "cu_physical_click":
                case "bg_physical_click":
                case "physical_click":
                case "cu_physical_type":
                case "bg_physical_type":
                case "physical_type":
                case "cu_script":
                case "script":
                    return true;
                default:
                    return false;
            }
        }

        private static bool CommandRequiresExecutionMutex(string command)
        {
            switch (command)
            {
                case "cu_action":
                case "bg_action":
                case "action":
                case "cu_batch":
                case "bg_batch":
                case "batch":
                case "cu_run":
                case "run":
                case "cu_physical_click":
                case "bg_physical_click":
                case "physical_click":
                case "cu_physical_type":
                case "bg_physical_type":
                case "physical_type":
                    return true;
                default:
                    return false;
            }
        }

        private static bool IsMutatingScriptCommand(string command, Dictionary<string, object> p)
        {
            if (command != "cu_script" && command != "script")
            {
                return false;
            }

            string mode = GetStringParam(p, "mode", "com_discover").Trim().ToLowerInvariant();
            if (mode == "adobe_jsx" || mode == "com_eval" || mode == "deeplink")
            {
                return true;
            }

            if (mode == "office_live")
            {
                string op = GetStringParam(p, "op", "").Trim().ToLowerInvariant();
                return op.StartsWith("write_", StringComparison.Ordinal) ||
                       op.StartsWith("insert_", StringComparison.Ordinal) ||
                       op.StartsWith("append_", StringComparison.Ordinal) ||
                       op.StartsWith("replace_", StringComparison.Ordinal) ||
                       op.StartsWith("set_", StringComparison.Ordinal);
            }

            return false;
        }

        private static bool IsPhysicalActionName(string op)
        {
            return op == "physical_click" || op == "cu_physical_click" || op == "bg_physical_click" ||
                   op == "physical_type" || op == "cu_physical_type" || op == "bg_physical_type";
        }

        private static bool CommandExpectsPhysicalFocus(string command, Dictionary<string, object> p)
        {
            switch (command)
            {
                case "cu_physical_click":
                case "bg_physical_click":
                case "physical_click":
                case "cu_physical_type":
                case "bg_physical_type":
                case "physical_type":
                    return true;
                case "cu_action":
                case "bg_action":
                case "action":
                {
                    string actOp = GetStringParam(p, "action", GetStringParam(p, "op", "")).Trim().ToLowerInvariant();
                    return IsPhysicalActionName(actOp);
                }
                case "cu_batch":
                case "bg_batch":
                case "batch":
                case "cu_run":
                case "run":
                {
                    ArrayList steps = ExtractBatchSteps(p);
                    if (steps != null && steps.Count > 0)
                    {
                        for (int i = 0; i < steps.Count; i++)
                        {
                            Dictionary<string, object> step = AsStringDict(steps[i]);
                            if (step == null) continue;
                            string op = GetStringParam(step, "action", GetStringParam(step, "op", "")).Trim().ToLowerInvariant();
                            if (IsPhysicalActionName(op))
                            {
                                return true;
                            }
                        }
                        return false;
                    }
                    string singleOp = GetStringParam(p, "action", GetStringParam(p, "op", "")).Trim().ToLowerInvariant();
                    return IsPhysicalActionName(singleOp);
                }
                default:
                    return false;
            }
        }

        private static ArrayList ExtractBatchSteps(Dictionary<string, object> p)
        {
            if (p == null) return null;
            string[] keys = new string[] { "steps", "actions", "operations", "commands" };
            for (int i = 0; i < keys.Length; i++)
            {
                if (p.ContainsKey(keys[i]) && p[keys[i]] != null)
                {
                    ArrayList list = AsArrayList(p[keys[i]]);
                    if (list != null) return list;
                }
            }
            return null;
        }

        private CachedElementEntry LookupCachedElement(Dictionary<string, object> p)
        {
            if (p == null) return null;
            string[] refKeys = new string[] { "ref", "ref_id", "element_ref", "target_ref" };
            for (int i = 0; i < refKeys.Length; i++)
            {
                string r = GetStringParam(p, refKeys[i], "").Trim();
                if (r.Length > 0 && _refLookup.ContainsKey(r))
                {
                    return _refLookup[r];
                }
            }
            return null;
        }

        private static string ExtractKeysOrTextForPolicy(Dictionary<string, object> p, string actionType)
        {
            if (p == null) return "";

            // Handle explicit modifiers + key combinations
            string modStr = "";
            if (p.ContainsKey("modifiers") && p["modifiers"] != null)
            {
                ArrayList mods = AsArrayList(p["modifiers"]);
                if (mods != null && mods.Count > 0)
                {
                    List<string> mParts = new List<string>();
                    for (int i = 0; i < mods.Count; i++)
                    {
                        if (mods[i] != null)
                        {
                            string ms = mods[i].ToString().Trim();
                            if (ms.Length > 0) mParts.Add(ms);
                        }
                    }
                    if (mParts.Count > 0)
                    {
                        modStr = string.Join("+", mParts.ToArray());
                    }
                }
                else
                {
                    modStr = p["modifiers"].ToString().Trim();
                }
            }

            string[] keyFields = new string[] { "hotkey", "keys", "key", "shortcut", "combo" };
            for (int i = 0; i < keyFields.Length; i++)
            {
                string fk = keyFields[i];
                if (!p.ContainsKey(fk) || p[fk] == null) continue;

                string valStr = "";
                ArrayList arr = AsArrayList(p[fk]);
                if (arr != null && !(p[fk] is string))
                {
                    List<string> kParts = new List<string>();
                    for (int j = 0; j < arr.Count; j++)
                    {
                        if (arr[j] != null)
                        {
                            string ks = arr[j].ToString().Trim();
                            if (ks.Length > 0) kParts.Add(ks);
                        }
                    }
                    valStr = string.Join("+", kParts.ToArray());
                }
                else
                {
                    valStr = p[fk].ToString().Trim();
                }

                if (valStr.Length > 0)
                {
                    if (modStr.Length > 0 && valStr.IndexOf('+') < 0)
                    {
                        return modStr + "+" + valStr;
                    }
                    return valStr;
                }
            }

            string textVal = GetStringParam(p, "text", GetStringParam(p, "value", "")).Trim();
            if (textVal.Length > 0)
            {
                return textVal;
            }
            return "";
        }

        private static string ExtractTargetNameForPolicy(Dictionary<string, object> p, CachedElementEntry cached, IntPtr hitChildHwnd, IntPtr rootHwnd)
        {
            List<string> parts = new List<string>(4);
            if (cached != null)
            {
                if (!string.IsNullOrEmpty(cached.Name)) parts.Add(cached.Name.Trim());
                if (!string.IsNullOrEmpty(cached.AutomationId)) parts.Add(cached.AutomationId.Trim());
                if (parts.Count == 0 && !string.IsNullOrEmpty(cached.SemanticKey)) parts.Add(cached.SemanticKey.Trim());
            }

            if (p != null)
            {
                string[] nameFields = new string[] { "name", "target_name", "label", "element_name", "automation_id", "text_match", "query" };
                for (int i = 0; i < nameFields.Length; i++)
                {
                    string v = GetStringParam(p, nameFields[i], "").Trim();
                    if (v.Length > 0)
                    {
                        parts.Add(v);
                        break;
                    }
                }
            }

            if (parts.Count == 0 && hitChildHwnd != IntPtr.Zero && hitChildHwnd != rootHwnd && NativeMethods.IsWindow(hitChildHwnd))
            {
                string win32Caption = (NativeMethods.GetControlWin32Text(hitChildHwnd) ?? "").Trim();
                if (win32Caption.Length > 0)
                {
                    parts.Add(win32Caption);
                }
            }

            return string.Join(" ", parts.ToArray()).Trim();
        }

        private static bool IsNonMutatingPolicyAction(string actionType)
        {
            if (string.IsNullOrEmpty(actionType)) return false;
            string low = actionType.Trim().ToLowerInvariant();
            return low == "expect" ||
                   low == "wait_el" ||
                   low == "sleep_ms" ||
                   low == "sleep" ||
                   low == "wait" ||
                   low == "wait_ms" ||
                   low == "wait_for_window" ||
                   low == "wait_window_closed" ||
                   low == "read" ||
                   low == "read_value" ||
                   low == "find" ||
                   low == "observe" ||
                   low == "cu_observe" ||
                   low == "grid_get" ||
                   low == "watch" ||
                   low == "wait_change" ||
                   low == "wait_for" ||
                   low == "cu_watch" ||
                   low == "screenshot" ||
                   low == "bg_screenshot" ||
                   low == "cu_screenshot";
        }

        private PolicyDecision EvaluateSingleStepPolicy(
            Dictionary<string, object> stepParams,
            string fallbackActionType,
            IntPtr inheritedHwnd,
            bool allowPointLookup,
            bool allowForegroundFallback,
            out IntPtr resolvedHwnd)
        {
            resolvedHwnd = IntPtr.Zero;
            if (_policyGuard == null) return null;

            string actionType = GetStringParam(
                stepParams,
                "action",
                GetStringParam(stepParams, "op", GetStringParam(stepParams, "type", fallbackActionType))).Trim();
            if (actionType.Length == 0) actionType = fallbackActionType;
            string actionLow = actionType.ToLowerInvariant();

            CachedElementEntry cached = LookupCachedElement(stepParams);
            IntPtr hitChild = IntPtr.Zero;

            IntPtr hwnd = IntPtr.Zero;
            if (actionLow == "expect")
            {
                bool hasDirectHwnd = stepParams != null && stepParams.ContainsKey("hwnd") && stepParams["hwnd"] != null && stepParams["hwnd"].ToString().Trim().Length > 0;
                if (hasDirectHwnd)
                {
                    hwnd = ParseHwndValue(stepParams["hwnd"]);
                }
                else if (cached != null && cached.WindowHwnd != IntPtr.Zero)
                {
                    hwnd = cached.WindowHwnd;
                }
                else if (inheritedHwnd != IntPtr.Zero)
                {
                    hwnd = inheritedHwnd;
                }
            }
            else
            {
                hwnd = ResolveWindowHwnd(stepParams);
                if (hwnd == IntPtr.Zero && cached != null && cached.WindowHwnd != IntPtr.Zero)
                {
                    hwnd = cached.WindowHwnd;
                }
                if (hwnd == IntPtr.Zero && inheritedHwnd != IntPtr.Zero)
                {
                    hwnd = inheritedHwnd;
                }
            }

            if (hwnd == IntPtr.Zero && allowPointLookup && stepParams != null &&
                stepParams.ContainsKey("x") && stepParams.ContainsKey("y"))
            {
                int px = GetIntParam(stepParams, "x", int.MinValue);
                int py = GetIntParam(stepParams, "y", int.MinValue);
                if (px != int.MinValue && py != int.MinValue)
                {
                    NativeMethods.POINT pt;
                    pt.X = px;
                    pt.Y = py;
                    hitChild = NativeMethods.WindowFromPoint(pt);
                    if (hitChild != IntPtr.Zero)
                    {
                        IntPtr root = NativeMethods.GetAncestor(hitChild, NativeMethods.GA_ROOT);
                        hwnd = root != IntPtr.Zero ? root : hitChild;
                    }
                }
            }
            if (hwnd == IntPtr.Zero && allowForegroundFallback)
            {
                hwnd = NativeMethods.GetForegroundWindow();
            }

            resolvedHwnd = hwnd;

            if (IsNonMutatingPolicyAction(actionLow))
            {
                // Non-mutating/wait steps keep Tier 0 hard deny, but never trigger Tier 2 confirmations.
                PolicyDecision readOnlyDecision = null;
                if (hwnd != IntPtr.Zero)
                {
                    readOnlyDecision = _policyGuard.Evaluate(hwnd, "snapshot", "", "");
                }
                else
                {
                    string roProc = GetStringParam(
                        stepParams,
                        "process",
                        GetStringParam(stepParams, "process_name", GetStringParam(stepParams, "filter_process", ""))).Trim();
                    if (roProc.Length > 0)
                    {
                        readOnlyDecision = _policyGuard.EvaluateProcessName(roProc, "", "snapshot", "", "");
                    }
                }
                if (readOnlyDecision != null && readOnlyDecision.PolicyTier == 0 && !readOnlyDecision.Allowed)
                {
                    return readOnlyDecision;
                }
                return null;
            }

            string targetName = ExtractTargetNameForPolicy(stepParams, cached, hitChild, hwnd);
            string keysOrText = ExtractKeysOrTextForPolicy(stepParams, actionType);

            if (hwnd != IntPtr.Zero)
            {
                return _policyGuard.Evaluate(hwnd, actionType, targetName, keysOrText);
            }

            string explicitProc = GetStringParam(
                stepParams,
                "process",
                GetStringParam(stepParams, "process_name", GetStringParam(stepParams, "filter_process", ""))).Trim();
            if (explicitProc.Length > 0)
            {
                string explicitTitle = GetStringParam(stepParams, "title", GetStringParam(stepParams, "title_contains", "")).Trim();
                return _policyGuard.EvaluateProcessName(explicitProc, explicitTitle, actionType, targetName, keysOrText);
            }

            // Still evaluate global dangerous hotkeys/destructive actions even without a resolved HWND
            return _policyGuard.Evaluate(IntPtr.Zero, actionType, targetName, keysOrText);
        }

        private PolicyDecision EvaluateCommandPolicy(string command, Dictionary<string, object> p, out IntPtr resolvedTargetHwnd)
        {
            resolvedTargetHwnd = IntPtr.Zero;
            if (_policyGuard == null) return null;

            switch (command)
            {
                case "cu_list_windows":
                case "bg_list_windows":
                {
                    IntPtr explicitHwnd = (p != null && p.ContainsKey("hwnd")) ? ParseHwndValue(p["hwnd"]) : IntPtr.Zero;
                    resolvedTargetHwnd = explicitHwnd;
                    if (explicitHwnd != IntPtr.Zero)
                    {
                        return _policyGuard.Evaluate(explicitHwnd, "list_windows", "", "");
                    }
                    string explicitProc = GetStringParam(
                        p,
                        "process",
                        GetStringParam(p, "process_name", GetStringParam(p, "filter_process", ""))).Trim();
                    if (explicitProc.Length > 0)
                    {
                        return _policyGuard.EvaluateProcessName(explicitProc, "", "list_windows", "", "");
                    }
                    return null;
                }

                case "cu_observe":
                case "observe":
                case "cu_inspect":
                case "inspect":
                case "cu_snapshot":
                case "bg_snapshot":
                case "cu_find":
                case "bg_find":
                case "cu_grid_get":
                case "bg_grid_get":
                case "cu_ocr_window":
                case "bg_ocr_window":
                case "cu_watch":
                case "watch":
                case "cu_read_fast":
                case "read_fast":
                {
                    CachedElementEntry cached = LookupCachedElement(p);
                    IntPtr hwnd = ResolveWindowHwnd(p);
                    if (hwnd == IntPtr.Zero && cached != null) hwnd = cached.WindowHwnd;
                    resolvedTargetHwnd = hwnd;
                    if (hwnd != IntPtr.Zero)
                    {
                        return _policyGuard.Evaluate(hwnd, command, "", "");
                    }
                    string explicitProc = GetStringParam(
                        p,
                        "process",
                        GetStringParam(p, "process_name", GetStringParam(p, "filter_process", ""))).Trim();
                    if (explicitProc.Length > 0)
                    {
                        return _policyGuard.EvaluateProcessName(explicitProc, "", command, "", "");
                    }
                    return null;
                }

                case "cu_screenshot":
                case "bg_screenshot":
                {
                    IntPtr hwnd = ResolveWindowHwnd(p);
                    if (hwnd == IntPtr.Zero)
                    {
                        string explicitProc = GetStringParam(
                            p,
                            "process",
                            GetStringParam(p, "process_name", GetStringParam(p, "filter_process", ""))).Trim();
                        if (explicitProc.Length > 0)
                        {
                            return _policyGuard.EvaluateProcessName(explicitProc, "", "screenshot", "", "");
                        }
                        // Full-screen screenshot: ensure foreground window is not a Tier 0 password manager/UAC
                        hwnd = NativeMethods.GetForegroundWindow();
                    }
                    resolvedTargetHwnd = hwnd;
                    return hwnd != IntPtr.Zero ? _policyGuard.Evaluate(hwnd, "screenshot", "", "") : null;
                }

                case "cu_action":
                case "bg_action":
                case "action":
                {
                    string actOp = GetStringParam(p, "action", GetStringParam(p, "op", "")).Trim().ToLowerInvariant();
                    bool isActPhysClick = (actOp == "physical_click" || actOp == "cu_physical_click" || actOp == "bg_physical_click");
                    bool isActPhysType = (actOp == "physical_type" || actOp == "cu_physical_type" || actOp == "bg_physical_type");
                    return EvaluateSingleStepPolicy(p, "action", IntPtr.Zero, isActPhysClick, isActPhysClick || isActPhysType, out resolvedTargetHwnd);
                }

                case "cu_run":
                case "run":
                {
                    ArrayList runSteps = ExtractBatchSteps(p);
                    if (runSteps != null && runSteps.Count > 0)
                    {
                        goto case "cu_batch";
                    }
                    string runAct = GetStringParam(p, "action", GetStringParam(p, "op", "")).Trim().ToLowerInvariant();
                    if (runAct.Length == 0)
                    {
                        return null;
                    }
                    bool isRunPhysClick = (runAct == "physical_click" || runAct == "cu_physical_click" || runAct == "bg_physical_click");
                    bool isRunPhysType = (runAct == "physical_type" || runAct == "cu_physical_type" || runAct == "bg_physical_type");
                    return EvaluateSingleStepPolicy(p, "action", IntPtr.Zero, isRunPhysClick, isRunPhysClick || isRunPhysType, out resolvedTargetHwnd);
                }

                case "cu_physical_click":
                case "bg_physical_click":
                case "physical_click":
                    return EvaluateSingleStepPolicy(p, "physical_click", IntPtr.Zero, true, true, out resolvedTargetHwnd);

                case "cu_physical_type":
                case "bg_physical_type":
                case "physical_type":
                    return EvaluateSingleStepPolicy(p, "physical_type", IntPtr.Zero, false, true, out resolvedTargetHwnd);

                case "cu_batch":
                case "bg_batch":
                case "batch":
                case "cu_watch_react":
                case "watch_react":
                {
                    IntPtr baseHwnd = ResolveWindowHwnd(p);
                    resolvedTargetHwnd = baseHwnd;

                    if (baseHwnd != IntPtr.Zero)
                    {
                        PolicyDecision baseDecision = _policyGuard.Evaluate(baseHwnd, "snapshot", "", "");
                        if (baseDecision != null && !baseDecision.Allowed)
                        {
                            return baseDecision;
                        }
                    }
                    else
                    {
                        string explicitProc = GetStringParam(
                            p,
                            "process",
                            GetStringParam(p, "process_name", GetStringParam(p, "filter_process", ""))).Trim();
                        if (explicitProc.Length > 0)
                        {
                            PolicyDecision procDecision = _policyGuard.EvaluateProcessName(explicitProc, "", "snapshot", "", "");
                            if (procDecision != null && !procDecision.Allowed)
                            {
                                return procDecision;
                            }
                        }
                    }

                    ArrayList steps = (command == "cu_watch_react" || command == "watch_react")
                        ? (p != null && p.ContainsKey("then_batch") ? AsArrayList(p["then_batch"]) : null)
                        : ExtractBatchSteps(p);

                    PolicyDecision highestConfirmed = null;
                    if (steps != null)
                    {
                        for (int i = 0; i < steps.Count; i++)
                        {
                            Dictionary<string, object> step = AsStringDict(steps[i]);
                            if (step == null) continue;
                            string stepOp = GetStringParam(step, "action", GetStringParam(step, "op", "action")).Trim().ToLowerInvariant();
                            bool isPhysClick = (stepOp == "physical_click" || stepOp == "cu_physical_click" || stepOp == "bg_physical_click");
                            bool isPhysType = (stepOp == "physical_type" || stepOp == "cu_physical_type" || stepOp == "bg_physical_type");
                            IntPtr stepHwnd;
                            PolicyDecision stepDecision = EvaluateSingleStepPolicy(
                                step,
                                "action",
                                baseHwnd,
                                isPhysClick,
                                isPhysClick || isPhysType,
                                out stepHwnd);
                            if (resolvedTargetHwnd == IntPtr.Zero && stepHwnd != IntPtr.Zero)
                            {
                                resolvedTargetHwnd = stepHwnd;
                            }
                            if (stepDecision != null)
                            {
                                if (!stepDecision.Allowed)
                                {
                                    return stepDecision;
                                }
                                if (stepDecision.UserConfirmed && stepDecision.PolicyTier == 2)
                                {
                                    highestConfirmed = stepDecision;
                                }
                            }
                        }
                    }
                    return highestConfirmed;
                }

                default:
                    return null;
            }
        }

        private Dictionary<string, object> BuildPolicyDeniedResponse(string command, IntPtr targetHwnd, PolicyDecision decision)
        {
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            res["error_code"] = decision.PolicyTier == 0 ? "POLICY_TIER0_DENY" : "POLICY_TIER2_DENIED";
            res["policy_tier"] = decision.PolicyTier;
            res["error"] = !string.IsNullOrEmpty(decision.Reason)
                ? decision.Reason
                : "Blocked by desktop security policy.";
            res["recovery_hint"] = !string.IsNullOrEmpty(decision.RecoveryHint)
                ? decision.RecoveryHint
                : "Operazione bloccata dalla policy di sicurezza.";
            res["command"] = command;
            if (!string.IsNullOrEmpty(decision.ProcessName))
            {
                res["process"] = decision.ProcessName;
            }
            if (!string.IsNullOrEmpty(decision.MatchedRule))
            {
                res["matched_rule"] = decision.MatchedRule;
            }
            if (targetHwnd != IntPtr.Zero)
            {
                res["hwnd"] = FormatHwnd(targetHwnd);
            }
            return res;
        }

        private Dictionary<string, object> BuildDesktopBusyResponse(string command, IntPtr targetHwnd, int timeoutMs)
        {
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            res["error_code"] = "DESKTOP_BUSY";
            res["error"] = "Desktop execution mutex timeout after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms.";
            res["recovery_hint"] = "Un altro agente sta eseguendo un'azione desktop; riprova tra 2-3 secondi.";
            res["command"] = command;
            if (targetHwnd != IntPtr.Zero)
            {
                res["hwnd"] = FormatHwnd(targetHwnd);
            }
            return res;
        }

        private static void AttachFocusWatchTelemetry(
            Dictionary<string, object> result,
            FocusWatchResult watchRes,
            bool physicalExpected,
            IntPtr resolvedTargetHwnd)
        {
            if (result == null || watchRes == null) return;

            IntPtr effectiveTargetHwnd = resolvedTargetHwnd;
            if (effectiveTargetHwnd == IntPtr.Zero && result.ContainsKey("hwnd") && result["hwnd"] != null)
            {
                effectiveTargetHwnd = ParseHwndValue(result["hwnd"]);
            }

            bool resultAlreadyForcedSteal = result.ContainsKey("focus_stolen") &&
                                            result["focus_stolen"] is bool &&
                                            (bool)result["focus_stolen"];
            bool windowClosedFlag = result.ContainsKey("window_closed") &&
                                    result["window_closed"] is bool &&
                                    (bool)result["window_closed"];
            string resAction = (result.ContainsKey("action") && result["action"] != null)
                ? result["action"].ToString().Trim().ToLowerInvariant()
                : "";
            bool isLaunchAppAction = string.Equals(resAction, "launch_app", StringComparison.Ordinal);
            bool physiologicalCloseHandoff =
                !isLaunchAppAction &&
                !physicalExpected &&
                !resultAlreadyForcedSteal &&
                (windowClosedFlag || (effectiveTargetHwnd != IntPtr.Zero && !NativeMethods.IsWindow(effectiveTargetHwnd)));

            if (physiologicalCloseHandoff)
            {
                result["focus_steal_count"] = 0;
                result["focus_stolen"] = false;
                return;
            }

            result["focus_steal_count"] = watchRes.FocusStealCount;
            if (watchRes.FocusStealCount > 0)
            {
                List<Dictionary<string, object>> eventsList = new List<Dictionary<string, object>>(watchRes.FocusStealEvents.Count);
                for (int i = 0; i < watchRes.FocusStealEvents.Count; i++)
                {
                    eventsList.Add(watchRes.FocusStealEvents[i].ToDictionary());
                }
                result["focus_steal_events"] = eventsList;

                if (!physicalExpected)
                {
                    result["focus_stolen"] = true;
                    if (!result.ContainsKey("reason"))
                    {
                        result["reason"] = "TRANSIENT_FOREGROUND_STEAL";
                    }
                }
            }
        }

        private Dictionary<string, object> HandleInspect(Dictionary<string, object> p)
        {
            string mode = GetStringParam(p, "mode", "snapshot").Trim().ToLowerInvariant();
            if (mode.Length == 0)
            {
                mode = "snapshot";
            }

            switch (mode)
            {
                case "snapshot":
                    return HandleSnapshot(p);
                case "find":
                {
                    Dictionary<string, object> findRes = HandleFind(p);
                    if (findRes != null)
                    {
                        int count = 0;
                        if (findRes.ContainsKey("count") && findRes["count"] != null)
                        {
                            int.TryParse(findRes["count"].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out count);
                        }
                        if (count == 0 && !findRes.ContainsKey("recovery_hint"))
                        {
                            findRes["recovery_hint"] = "0 elementi trovati; prova filter_text piu corto, mode:'snapshot' o mode:'ocr'.";
                        }
                    }
                    return findRes;
                }
                case "grid":
                    return HandleGridGet(p);
                case "ocr":
                    return HandleOcrWindow(p);
                default:
                {
                    Dictionary<string, object> errRes = new Dictionary<string, object>();
                    errRes["ok"] = false;
                    errRes["error_code"] = "INVALID_INSPECT_MODE";
                    errRes["error"] = "Unsupported cu_inspect mode: '" + mode + "'.";
                    errRes["recovery_hint"] = "Usa mode: 'snapshot' | 'find' | 'grid' | 'ocr'.";
                    return errRes;
                }
            }
        }

        private static int CountDisplayMonitors()
        {
            int count = 0;
            NativeMethods.EnumDisplayMonitors(
                IntPtr.Zero,
                IntPtr.Zero,
                delegate(IntPtr hMonitor, IntPtr hdcMonitor, IntPtr lprcMonitor, IntPtr dwData)
                {
                    count++;
                    return true;
                },
                IntPtr.Zero);
            return count;
        }

        private Dictionary<string, object> HandleObserveWithOptionalStatus(Dictionary<string, object> p)
        {
            Dictionary<string, object> obsRes = HandleObserve(p);
            if (obsRes == null || !GetBoolParam(p, "include_status", false))
            {
                return obsRes;
            }

            Dictionary<string, object> rawStatus = null;
            try
            {
                rawStatus = HandleStatus();
            }
            catch
            {
                rawStatus = null;
            }

            bool workerAlive = true;
            if (rawStatus != null && rawStatus.ContainsKey("worker_alive") && rawStatus["worker_alive"] is bool)
            {
                workerAlive = (bool)rawStatus["worker_alive"];
            }
            else if (rawStatus != null && rawStatus.ContainsKey("ok") && rawStatus["ok"] is bool)
            {
                workerAlive = (bool)rawStatus["ok"];
            }

            int workerPid = Process.GetCurrentProcess().Id;
            if (rawStatus != null && rawStatus.ContainsKey("worker_pid") && rawStatus["worker_pid"] != null)
            {
                int parsedPid;
                if (int.TryParse(rawStatus["worker_pid"].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsedPid))
                {
                    workerPid = parsedPid;
                }
            }
            else if (rawStatus != null && rawStatus.ContainsKey("pid") && rawStatus["pid"] != null)
            {
                int parsedPid;
                if (int.TryParse(rawStatus["pid"].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsedPid))
                {
                    workerPid = parsedPid;
                }
            }

            string dpiAwareness = !string.IsNullOrEmpty(_dpiModeLabel) ? _dpiModeLabel : Program.DpiAwarenessLevel;
            if (rawStatus != null && rawStatus.ContainsKey("dpi_awareness") && rawStatus["dpi_awareness"] != null)
            {
                string s = rawStatus["dpi_awareness"].ToString().Trim();
                if (s.Length > 0) dpiAwareness = s;
            }
            else if (rawStatus != null && rawStatus.ContainsKey("dpi_mode") && rawStatus["dpi_mode"] != null)
            {
                string s = rawStatus["dpi_mode"].ToString().Trim();
                if (s.Length > 0) dpiAwareness = s;
            }

            int monitorsCount = 0;
            if (rawStatus != null && rawStatus.ContainsKey("monitors_count") && rawStatus["monitors_count"] != null)
            {
                int.TryParse(rawStatus["monitors_count"].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out monitorsCount);
            }
            if (monitorsCount <= 0 && rawStatus != null && rawStatus.ContainsKey("monitors") && rawStatus["monitors"] is ICollection)
            {
                monitorsCount = ((ICollection)rawStatus["monitors"]).Count;
            }
            if (monitorsCount <= 0 && obsRes.ContainsKey("monitors") && obsRes["monitors"] is ICollection)
            {
                monitorsCount = ((ICollection)obsRes["monitors"]).Count;
            }
            if (monitorsCount <= 0)
            {
                monitorsCount = CountDisplayMonitors();
            }

            bool policyLoaded = _policyGuard != null && _policyGuard.PolicyLoaded;
            string policySource = (_policyGuard != null && !string.IsNullOrEmpty(_policyGuard.PolicySource))
                ? _policyGuard.PolicySource
                : "default";
            bool focusHookActive = _focusTelemetry != null && _focusTelemetry.IsHookActive;

            Dictionary<string, object> statusSummary = new Dictionary<string, object>();
            statusSummary["worker_alive"] = workerAlive;
            statusSummary["worker_pid"] = workerPid;
            statusSummary["dpi_awareness"] = dpiAwareness ?? "";
            statusSummary["monitors_count"] = monitorsCount;
            statusSummary["policy_loaded"] = policyLoaded;
            statusSummary["policy_source"] = policySource;
            statusSummary["focus_hook_active"] = focusHookActive;
            if (rawStatus != null && rawStatus.ContainsKey("doctor") && rawStatus["doctor"] != null)
            {
                obsRes["doctor"] = rawStatus["doctor"];
            }

            obsRes["status"] = statusSummary;
            obsRes["worker_alive"] = workerAlive;
            obsRes["worker_pid"] = workerPid;
            obsRes["dpi_awareness"] = dpiAwareness ?? "";
            obsRes["monitors_count"] = monitorsCount;
            obsRes["policy_loaded"] = policyLoaded;
            obsRes["focus_hook_active"] = focusHookActive;
            return obsRes;
        }

        private Dictionary<string, object> HandleRun(Dictionary<string, object> p)
        {
            ArrayList steps = ExtractBatchSteps(p);
            if (steps != null && steps.Count > 0)
            {
                return HandleBatch(p);
            }

            string actionName = GetStringParam(p, "action", GetStringParam(p, "op", "")).Trim();
            if (actionName.Length > 0)
            {
                return HandleAction(p);
            }

            Dictionary<string, object> errRes = new Dictionary<string, object>();
            errRes["ok"] = false;
            errRes["error_code"] = "INVALID_RUN_PARAMS";
            errRes["error"] = "cu_run requires either a non-empty 'steps' array or an 'action' string.";
            errRes["recovery_hint"] = "Specifica 'action' (azione singola) oppure 'steps' (array batch).";
            return errRes;
        }

        private Dictionary<string, object> DispatchCommandCore(string command, Dictionary<string, object> p)
        {
            switch (command)
            {
                case "cu_observe":
                case "observe":
                    return HandleObserveWithOptionalStatus(p);
                case "cu_list_windows":
                case "bg_list_windows":
                    return HandleListWindows(p);
                case "cu_inspect":
                case "inspect":
                    return HandleInspect(p);
                case "cu_snapshot":
                case "bg_snapshot":
                    return HandleSnapshot(p);
                case "cu_find":
                case "bg_find":
                    return HandleFind(p);
                case "cu_action":
                case "bg_action":
                case "action":
                    return HandleAction(p);
                case "cu_run":
                case "run":
                    return HandleRun(p);
                case "cu_watch":
                case "watch":
                    return HandleWatch(p);
                case "cu_read_fast":
                case "read_fast":
                    return HandleReadFast(p);
                case "cu_watch_react":
                case "watch_react":
                    if (IsWatchReactReadOnly(p))
                    {
                        _suppressBeginActiveOpDepth++;
                        try
                        {
                            return HandleWatchReact(p);
                        }
                        finally
                        {
                            _suppressBeginActiveOpDepth--;
                        }
                    }
                    return HandleWatchReact(p);
                case "cu_grid_get":
                case "bg_grid_get":
                    return HandleGridGet(p);
                case "cu_batch":
                case "bg_batch":
                case "batch":
                    return HandleBatch(p);
                case "cu_ocr_window":
                case "bg_ocr_window":
                    return HandleOcrWindow(p);
                case "cu_screenshot":
                case "bg_screenshot":
                    return HandleScreenshot(p);
                case "cu_physical_click":
                case "bg_physical_click":
                case "physical_click":
                    return HandlePhysicalClick(p);
                case "cu_physical_type":
                case "bg_physical_type":
                case "physical_type":
                    return HandlePhysicalType(p);
                case "cu_script":
                case "script":
                    if (IsMutatingScriptCommand(command, p))
                    {
                        Stopwatch scriptSw = Stopwatch.StartNew();
                        BeginActiveOperation(p);
                        try
                        {
                            if (IsPanicStopRequested())
                            {
                                scriptSw.Stop();
                                return BuildAbortedResponse("cu_script", IntPtr.Zero, null, scriptSw.ElapsedMilliseconds);
                            }
                            return _comScriptEngine.Execute(p);
                        }
                        finally
                        {
                            EndActiveOperation();
                        }
                    }
                    return _comScriptEngine.Execute(p);
                default:
                    throw new ArgumentException("Unsupported worker command: " + command);
            }
        }

        public Dictionary<string, object> ExecuteCommand(string command, Dictionary<string, object> p)
        {
            EnsureZeroFocusMode();

            if (command == "cu_status" || command == "bg_status")
            {
                return HandleStatus();
            }

            if (command == "cu_panic_stop" || command == "panic_stop")
            {
                TriggerPanicStop(GetStringParam(p, "source", "MANUAL_RPC_PANIC_STOP"));
                Dictionary<string, object> pRes = new Dictionary<string, object>();
                pRes["ok"] = true;
                pRes["status"] = "aborted";
                pRes["stopped_by_user"] = true;
                pRes["reason"] = "PANIC_STOP_TRIGGERED";
                return pRes;
            }

            if (command == "cu_panic_reset" || command == "panic_reset")
            {
                ClearPanicLatch();
                try
                {
                    if (_sharedView != null)
                    {
                        _sharedView.Write(8, 0);
                        _sharedView.Write(0, 0);
                        _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                    }
                    if (_stopEvent != null) _stopEvent.Reset();
                    if (_stateEvent != null) _stateEvent.Set();
                }
                catch
                {
                }
                Dictionary<string, object> rRes = new Dictionary<string, object>();
                rRes["ok"] = true;
                rRes["reset"] = true;
                return rRes;
            }

            if (!IsSupportedOperationalCommand(command))
            {
                throw new ArgumentException("Unsupported worker command: " + command);
            }

            // 0. Session-Level Panic Stop Gate (before policy, mutex, and BeginActiveOperation)
            Dictionary<string, object> panicGatedRes = CheckPanicGateBeforeCommand(command, p);
            if (panicGatedRes != null)
            {
                return panicGatedRes;
            }

            // 1. 3-Tier Security Policy Evaluation (before mutex & focus watch)
            IntPtr resolvedTargetHwnd;
            PolicyDecision policyDecision = EvaluateCommandPolicy(command, p, out resolvedTargetHwnd);
            if (policyDecision != null && !policyDecision.Allowed)
            {
                return BuildPolicyDeniedResponse(command, resolvedTargetHwnd, policyDecision);
            }

            // 2. Cross-Process Execution Mutex for mutating desktop commands
            bool needsMutex = CommandRequiresExecutionMutex(command) || IsMutatingScriptCommand(command, p);
            ExecutionMutexGuard execLock = null;
            if (needsMutex)
            {
                int timeoutMs = GetIntParam(p, "exec_lock_timeout_ms", ExecutionMutexGuard.DefaultTimeoutMs);
                if (timeoutMs < 200) timeoutMs = 200;
                if (timeoutMs > 60000) timeoutMs = 60000;

                execLock = ExecutionMutexGuard.Acquire(timeoutMs);
                if (!execLock.IsAcquired)
                {
                    int waitTimeout = execLock.TimeoutMs;
                    execLock.Dispose();
                    return BuildDesktopBusyResponse(command, resolvedTargetHwnd, waitTimeout);
                }
            }

            try
            {
                // 3. Real-Time Focus Steal Telemetry via SetWinEventHook
                bool physicalExpected = CommandExpectsPhysicalFocus(command, p);
                IntPtr allowedForegroundHwnd = physicalExpected
                    ? resolvedTargetHwnd
                    : NativeMethods.GetForegroundWindow();

                if (_focusTelemetry != null)
                {
                    _focusTelemetry.BeginFocusWatch(allowedForegroundHwnd, physicalExpected);
                }

                Dictionary<string, object> result = null;
                FocusWatchResult watchRes = null;
                try
                {
                    result = DispatchCommandCore(command, p);
                }
                finally
                {
                    if (_focusTelemetry != null)
                    {
                        watchRes = _focusTelemetry.EndFocusWatch();
                    }
                }

                AttachFocusWatchTelemetry(result, watchRes, physicalExpected, resolvedTargetHwnd);
                if (policyDecision != null && policyDecision.PolicyTier == 2 && policyDecision.UserConfirmed &&
                    result != null && !result.ContainsKey("policy_tier"))
                {
                    result["policy_tier"] = 2;
                }
                return result;
            }
            finally
            {
                if (execLock != null)
                {
                    execLock.Dispose();
                }
            }
        }

        private static Dictionary<string, object> AsStringDict(object obj)
        {
            Dictionary<string, object> d = obj as Dictionary<string, object>;
            if (d != null) return d;
            IDictionary<string, object> id = obj as IDictionary<string, object>;
            if (id != null) return new Dictionary<string, object>(id);
            IDictionary rawDict = obj as IDictionary;
            if (rawDict != null)
            {
                Dictionary<string, object> copy = new Dictionary<string, object>();
                foreach (DictionaryEntry de in rawDict)
                {
                    if (de.Key != null)
                    {
                        copy[de.Key.ToString()] = de.Value;
                    }
                }
                return copy;
            }
            return null;
        }

        private static ArrayList AsArrayList(object obj)
        {
            if (obj == null) return null;
            if (obj is ArrayList) return (ArrayList)obj;
            if (obj is object[]) return new ArrayList((object[])obj);
            IList list = obj as IList;
            if (list != null) return new ArrayList(list);
            return null;
        }


        private static string GetStringParam(Dictionary<string, object> p, string key, string defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                return p[key].ToString();
            }
            return defaultVal;
        }

        private static int GetIntParam(Dictionary<string, object> p, string key, int defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                int v;
                if (int.TryParse(p[key].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
                {
                    return v;
                }
            }
            return defaultVal;
        }

        private static double GetDoubleParam(Dictionary<string, object> p, string key, double defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                double v;
                if (double.TryParse(p[key].ToString(), NumberStyles.Float, CultureInfo.InvariantCulture, out v))
                {
                    return v;
                }
            }
            return defaultVal;
        }

        private static bool GetBoolParam(Dictionary<string, object> p, string key, bool defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                if (p[key] is bool) return (bool)p[key];
                bool b;
                if (bool.TryParse(p[key].ToString(), out b)) return b;
            }
            return defaultVal;
        }

        private static HashSet<string> GetStringSetParam(Dictionary<string, object> p, string key)
        {
            if (p == null || !p.ContainsKey(key) || p[key] == null) return null;
            HashSet<string> set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            IEnumerable enumerable = p[key] as IEnumerable;
            if (enumerable != null && !(p[key] is string))
            {
                foreach (object item in enumerable)
                {
                    if (item != null) set.Add(item.ToString().Trim());
                }
            }
            return set.Count > 0 ? set : null;
        }


        private static bool IsWatchReactReadOnly(Dictionary<string, object> p)
        {
            if (p == null) return false;
            if (GetBoolParam(p, "show_overlay", false) || GetBoolParam(p, "simulate_panic_stop", false))
            {
                return false;
            }
            if (!p.ContainsKey("then_batch") || p["then_batch"] == null)
            {
                return true;
            }
            ArrayList steps = AsArrayList(p["then_batch"]);
            if (steps == null || steps.Count == 0)
            {
                return true;
            }
            for (int i = 0; i < steps.Count; i++)
            {
                Dictionary<string, object> step = AsStringDict(steps[i]);
                if (step == null) return false;
                string op = GetStringParam(step, "action", GetStringParam(step, "op", "")).Trim().ToLowerInvariant();
                if (op != "read" && op != "read_value" && op != "find" &&
                    op != "observe" && op != "cu_observe" && op != "grid_get" &&
                    op != "inspect" && op != "cu_inspect" &&
                    op != "screenshot" && op != "bg_screenshot" && op != "cu_screenshot" &&
                    op != "sleep_ms")
                {
                    return false;
                }
            }
            return true;
        }

        public void Dispose()
        {
            try
            {
                if (_comScriptEngine != null)
                {
                    _comScriptEngine.Dispose();
                }
            }
            catch
            {
            }

            try
            {
                if (_focusTelemetry != null)
                {
                    _focusTelemetry.Dispose();
                    _focusTelemetry = null;
                }
            }
            catch
            {
            }

            try
            {
                if (_sharedView != null)
                {
                    _sharedView.Write(0, 3); // State = 3 (SHUTDOWN)
                    _sharedView.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                }
                if (_stateEvent != null) _stateEvent.Set();
            }
            catch
            {
            }

            try
            {
                ReleaseAllHeldPhysicalInputs();
            }
            catch
            {
            }

            try
            {
                DisposeSyntheticPointerDevices();
            }
            catch
            {
            }

            try
            {
                InputLockGuard.Shutdown();
                _panicHookInstalled = false;
            }
            catch
            {
            }

            try
            {
                if (_spawnedOverlayProc != null && !_spawnedOverlayProc.HasExited)
                {
                    if (!_spawnedOverlayProc.WaitForExit(250))
                    {
                        _spawnedOverlayProc.Kill();
                    }
                    _spawnedOverlayProc.Dispose();
                    _spawnedOverlayProc = null;
                }
            }
            catch
            {
            }

            try
            {
                lock (_activeOpLock)
                {
                    _activeOpDepth = 0;
                    if (_activeOpHeartbeatTimer != null)
                    {
                        _activeOpHeartbeatTimer.Dispose();
                        _activeOpHeartbeatTimer = null;
                    }
                }
            }
            catch
            {
            }

            try { if (_sharedView != null) { _sharedView.Dispose(); _sharedView = null; } } catch { }
            try { if (_sharedMmf != null) { _sharedMmf.Dispose(); _sharedMmf = null; } } catch { }
            try { if (_stopEvent != null) { _stopEvent.Dispose(); _stopEvent = null; } } catch { }
            try { if (_stateEvent != null) { _stateEvent.Dispose(); _stateEvent = null; } } catch { }
            try { if (_panicCts != null) { _panicCts.Dispose(); _panicCts = null; } } catch { }

            foreach (SnapshotSession s in _snapshots)
            {
                s.Dispose();
            }
            _snapshots.Clear();
            _refLookup.Clear();
            _snapshotBaselines.Clear();
            UiaCom.SafeRelease(ref _uia2);
            if (_startupDesktopScope != null)
            {
                _startupDesktopScope.Dispose();
                _startupDesktopScope = null;
            }
        }
    }
}
