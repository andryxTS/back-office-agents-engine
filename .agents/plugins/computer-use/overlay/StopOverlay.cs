// ============================================================================
// Computer-Use 3-Level Panic / Stop Safety Daemon (StopOverlay.cs)
// Compiles with csc.exe /target:winexe (C# 5 / .NET 4.8, Zero external deps)
// Implements 3 Visual States + 3 Panic Layers:
//  - Visual State 0: Hidden (Read-Only / Idle)
//  - Visual State 1: Draggable/Closable TopMost No-Activate Panic Buttons ("■ ARRESTA (ESC)")
//                    with 7s inactivity auto-hide, persistent overlay_pos.json & 1.5s "🛑 ARRESTATO" feedback
//  - Visual State 2: Active Panic Buttons + Semi-Transparent Click-Through
//                    Central Overlay ("🤖 Controllo PC temporaneo — Premi ESC per interrompere")
//  - System Tray Icon (Green=Idle, Yellow=Active, Red=Stopped) + Context Menu
//  - Global Hardware Keyboard Hook (WH_KEYBOARD_LL on physical ESC / Pause)
//  - Physical Overlay Rects IPC (Local\AntigravityComputerUseOverlayRects)
// ============================================================================

using System;
using System.Collections.Generic;
using Microsoft.Win32;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Antigravity.ComputerUse.Overlay
{
    internal static class OverlayNative
    {
        public const int WS_EX_TRANSPARENT = 0x00000020;
        public const int WS_EX_TOPMOST = 0x00000008;
        public const int WS_EX_TOOLWINDOW = 0x00000080;
        public const int WS_EX_LAYERED = 0x00080000;
        public const int WS_EX_NOACTIVATE = 0x08000000;

        public const int SW_HIDE = 0;
        public const int SW_SHOWNOACTIVATE = 4;

        public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
        public const uint SWP_NOSIZE = 0x0001;
        public const uint SWP_NOMOVE = 0x0002;
        public const uint SWP_NOACTIVATE = 0x0010;

        public const uint LWA_ALPHA = 0x00000002;
        public const byte AC_SRC_OVER = 0x00;
        public const byte AC_SRC_ALPHA = 0x01;
        public const uint ULW_ALPHA = 0x00000002;

        [StructLayout(LayoutKind.Sequential)]
        public struct WIN_POINT
        {
            public int X;
            public int Y;
            public WIN_POINT(int x, int y) { X = x; Y = y; }
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct WIN_SIZE
        {
            public int Width;
            public int Height;
            public WIN_SIZE(int w, int h) { Width = w; Height = h; }
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct WIN_RECT
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        public const uint GA_ROOT = 2;
        public const uint GW_OWNER = 4;
        public const int DWMWA_CLOAKED = 14;

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool IsWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool GetWindowRect(IntPtr hWnd, out WIN_RECT lpRect);

        [DllImport("user32.dll")]
        public static extern IntPtr WindowFromPoint(WIN_POINT Point);

        [DllImport("user32.dll")]
        public static extern IntPtr GetAncestor(IntPtr hwnd, uint gaFlags);

        [DllImport("user32.dll")]
        public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);

        [DllImport("dwmapi.dll")]
        public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out int pvAttribute, int cbAttribute);

        public static bool IsWindowCloaked(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return false;
            try
            {
                int cloaked = 0;
                int hr = DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, out cloaked, sizeof(int));
                return hr == 0 && cloaked != 0;
            }
            catch
            {
                return false;
            }
        }

        public static IntPtr ResolveRootHwnd(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !IsWindow(hwnd)) return IntPtr.Zero;
            IntPtr root = GetAncestor(hwnd, GA_ROOT);
            return root != IntPtr.Zero ? root : hwnd;
        }

        public static bool IsTargetPointVisibleOnScreen(IntPtr targetHwnd, int screenX, int screenY, IntPtr ignoreSelfHwnd)
        {
            IntPtr root = ResolveRootHwnd(targetHwnd);
            if (root == IntPtr.Zero) return false;
            if (!IsWindowVisible(root) || IsIconic(root) || IsWindowCloaked(root))
            {
                return false;
            }

            WIN_RECT rc;
            if (!GetWindowRect(root, out rc)) return false;
            if (screenX < rc.Left || screenX >= rc.Right || screenY < rc.Top || screenY >= rc.Bottom)
            {
                return false;
            }

            WIN_POINT pt = new WIN_POINT(screenX, screenY);
            IntPtr hit = WindowFromPoint(pt);
            if (hit == IntPtr.Zero) return false;
            if (ignoreSelfHwnd != IntPtr.Zero && hit == ignoreSelfHwnd) return true;

            IntPtr hitRoot = ResolveRootHwnd(hit);
            if (hit == root || hitRoot == root)
            {
                return true;
            }
            if (hitRoot != IntPtr.Zero && GetWindow(hitRoot, GW_OWNER) == root)
            {
                return true;
            }
            return false;
        }

        [StructLayout(LayoutKind.Sequential, Pack = 1)]
        public struct BLENDFUNCTION
        {
            public byte BlendOp;
            public byte BlendFlags;
            public byte SourceConstantAlpha;
            public byte AlphaFormat;
        }

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr GetDC(IntPtr hWnd);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern IntPtr CreateCompatibleDC(IntPtr hDC);

        [DllImport("gdi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool DeleteDC(IntPtr hdc);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern IntPtr SelectObject(IntPtr hDC, IntPtr hObject);

        [DllImport("gdi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool DeleteObject(IntPtr hObject);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool UpdateLayeredWindow(
            IntPtr hwnd,
            IntPtr hdcDst,
            ref WIN_POINT pptDst,
            ref WIN_SIZE psize,
            IntPtr hdcSrc,
            ref WIN_POINT pptSrc,
            uint crKey,
            ref BLENDFUNCTION pblend,
            uint dwFlags);

        public const int WM_MOUSEACTIVATE = 0x0021;
        public const int MA_NOACTIVATE = 3;
        public const int WM_NCHITTEST = 0x0084;
        public const int HTTRANSPARENT = -1;

        public const int WH_KEYBOARD_LL = 13;
        public const int WM_KEYDOWN = 0x0100;
        public const int WM_SYSKEYDOWN = 0x0104;

        public const uint VK_PAUSE = 0x13;
        public const uint VK_ESCAPE = 0x1B;

        public const uint LLKHF_LOWER_IL_INJECTED = 0x00000002;
        public const uint LLKHF_INJECTED = 0x00000010;

        [StructLayout(LayoutKind.Sequential)]
        public struct KBDLLHOOKSTRUCT
        {
            public uint vkCode;
            public uint scanCode;
            public uint flags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        public delegate IntPtr LowLevelKeyboardProc(int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetWindowPos(
            IntPtr hWnd,
            IntPtr hWndInsertAfter,
            int X,
            int Y,
            int cx,
            int cy,
            uint uFlags);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetLayeredWindowAttributes(IntPtr hwnd, uint crKey, byte bAlpha, uint dwFlags);

        [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
        public static extern IntPtr SetWindowsHookEx(int idHook, LowLevelKeyboardProc lpfn, IntPtr hMod, uint dwThreadId);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool UnhookWindowsHookEx(IntPtr hhk);

        [DllImport("user32.dll")]
        public static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr GetModuleHandle(string lpModuleName);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool DestroyIcon(IntPtr hIcon);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("shcore.dll")]
        public static extern int SetProcessDpiAwareness(int awareness);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDPIAware();

        public static void EnableDpiAwareness()
        {
            try
            {
                if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return; // Per-Monitor V2
            }
            catch
            {
            }
            try
            {
                if (SetProcessDpiAwareness(2) == 0) return; // Per-Monitor V1
            }
            catch
            {
            }
            try
            {
                SetProcessDPIAware();
            }
            catch
            {
            }
        }
    }

    internal sealed class CornerButtonConfig
    {
        public string Id;
        public int X;
        public int Y;
        public bool Visible;

        public CornerButtonConfig(string id, int x, int y, bool visible)
        {
            Id = id;
            X = x;
            Y = y;
            Visible = visible;
        }
    }

    internal sealed class PanicCornerForm : Form
    {
        private static readonly Color ActiveBackColor = Color.FromArgb(220, 38, 38);
        private static readonly Color ActiveBorderColor = Color.FromArgb(254, 202, 202);
        private static readonly Color StoppedBackColor = Color.FromArgb(127, 29, 29);
        private static readonly Color StoppedBorderColor = Color.FromArgb(248, 113, 113);
        private static readonly Color GripHoverBackColor = Color.FromArgb(185, 28, 28);
        private static readonly Color CloseHoverBackColor = Color.FromArgb(153, 27, 27);
        private static readonly Color DividerColor = Color.FromArgb(140, 254, 202, 202);
        private static readonly Color CloseDisabledColor = Color.FromArgb(115, 255, 255, 255);

        private static readonly Color SubTextColor = Color.FromArgb(255, 254, 226, 226);

        private const int GRIP_ZONE_WIDTH = 26;
        private const int CLOSE_ZONE_WIDTH = 26;

        private readonly int _cornerIndex;
        private readonly Action _onPanicClick;
        private readonly Action<int, Point, bool> _onMoved;
        private readonly Action<int> _onCloseRequested;
        private readonly Font _textFont;
        private readonly Font _subTextFont;
        private readonly Font _hintFont;
        private readonly ToolTip _toolTip;
        private readonly System.Windows.Forms.Timer _hintTimer;

        private bool _stoppedMode = false;
        private bool _currentlyShown = false;
        private bool _canClose = true;
        private bool _isDragging = false;
        private bool _hoverGrip = false;
        private bool _hoverClose = false;
        private bool _lastCloseHintActive = false;
        private string _appLabel = "Programmi in uso AI";
        private string _lastToolTipText = "";
        private Point _dragStartScreen = Point.Empty;
        private Point _dragStartFormLoc = Point.Empty;
        private Rectangle _targetBounds;

        public bool IsDragging
        {
            get { return _isDragging; }
        }

        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= OverlayNative.WS_EX_TOPMOST |
                              OverlayNative.WS_EX_TOOLWINDOW |
                              OverlayNative.WS_EX_NOACTIVATE;
                return cp;
            }
        }

        public PanicCornerForm(
            int cornerIndex,
            Action onPanicClick,
            Action<int, Point, bool> onMoved,
            Action<int> onCloseRequested)
        {
            _cornerIndex = cornerIndex;
            _onPanicClick = onPanicClick;
            _onMoved = onMoved;
            _onCloseRequested = onCloseRequested;
            _textFont = new Font("Segoe UI", 11f, FontStyle.Bold);
            _subTextFont = new Font("Segoe UI", 9f, FontStyle.Regular);
            _hintFont = new Font("Segoe UI", 8.5f, FontStyle.Bold);
            _toolTip = new ToolTip();
            _toolTip.ShowAlways = true;
            _toolTip.AutoPopDelay = 3000;
            _toolTip.InitialDelay = 250;
            _toolTip.ReshowDelay = 100;

            _hintTimer = new System.Windows.Forms.Timer();
            _hintTimer.Interval = 1600;
            _hintTimer.Tick += delegate(object sender, EventArgs e)
            {
                _hintTimer.Stop();
                if (_lastCloseHintActive)
                {
                    _lastCloseHintActive = false;
                    this.Invalidate();
                }
            };

            this.Text = "AI Computer Use - Arresta";
            this.FormBorderStyle = FormBorderStyle.None;
            // Do NOT set this.TopMost = true: WinForms calls SetWindowPos(HWND_TOPMOST)
            // without SWP_NOACTIVATE during CreateHandle(), triggering spurious
            // EVENT_SYSTEM_FOREGROUND. WS_EX_TOPMOST is already set in CreateParams and
            // enforced with SWP_NOACTIVATE in ShowAtBounds/OnCornerMouseMove.
            this.ShowInTaskbar = false;
            this.StartPosition = FormStartPosition.Manual;
            this.AutoScaleMode = AutoScaleMode.None;
            this.DoubleBuffered = true;
            this.Cursor = Cursors.Hand;
            this.BackColor = ActiveBackColor;
            this.Size = new Size(280, 76);

            this.MouseDown += OnCornerMouseDown;
            this.MouseMove += OnCornerMouseMove;
            this.MouseUp += OnCornerMouseUp;
            this.MouseLeave += OnCornerMouseLeave;
            this.MouseCaptureChanged += OnCornerMouseCaptureChanged;
        }

        private Rectangle GetGripRect()
        {
            return new Rectangle(2, 2, GRIP_ZONE_WIDTH, Math.Max(1, this.Height - 4));
        }

        private Rectangle GetCloseRect()
        {
            return new Rectangle(Math.Max(2, this.Width - CLOSE_ZONE_WIDTH - 2), 2, CLOSE_ZONE_WIDTH, Math.Max(1, this.Height - 4));
        }

        private Rectangle GetStopRect()
        {
            int left = 2 + GRIP_ZONE_WIDTH;
            int width = Math.Max(1, this.Width - 4 - GRIP_ZONE_WIDTH - CLOSE_ZONE_WIDTH);
            return new Rectangle(left, 2, width, Math.Max(1, this.Height - 4));
        }

        private static Rectangle GetWorkingAreaForPoint(Point pt)
        {
            try
            {
                Screen scr = Screen.FromPoint(pt);
                if (scr != null)
                {
                    return scr.WorkingArea;
                }
            }
            catch
            {
            }
            if (Screen.PrimaryScreen != null)
            {
                return Screen.PrimaryScreen.WorkingArea;
            }
            return new Rectangle(0, 0, 1280, 800);
        }

        private void UpdateToolTipText(string text)
        {
            if (string.Equals(_lastToolTipText, text, StringComparison.Ordinal)) return;
            _lastToolTipText = text;
            try
            {
                _toolTip.SetToolTip(this, text);
            }
            catch
            {
            }
        }

        private void OnCornerMouseDown(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left && GetGripRect().Contains(e.Location))
            {
                _isDragging = true;
                _dragStartScreen = Control.MousePosition;
                _dragStartFormLoc = new Point(this.Left, this.Top);
                this.Cursor = Cursors.SizeAll;
                this.Capture = true;
                return;
            }

            if (e.Button == MouseButtons.Left && GetCloseRect().Contains(e.Location))
            {
                if (!_canClose)
                {
                    _lastCloseHintActive = true;
                    _hintTimer.Stop();
                    _hintTimer.Start();
                    UpdateToolTipText("Almeno un pulsante STOP deve restare attivo");
                    this.Invalidate();
                    return;
                }
                if (_onCloseRequested != null)
                {
                    _onCloseRequested(_cornerIndex);
                }
                return;
            }

            if (e.Button == MouseButtons.Left || e.Button == MouseButtons.Right)
            {
                if (_onPanicClick != null)
                {
                    _onPanicClick();
                }
            }
        }

        private void OnCornerMouseMove(object sender, MouseEventArgs e)
        {
            if (_isDragging)
            {
                Point cur = Control.MousePosition;
                int nx = _dragStartFormLoc.X + (cur.X - _dragStartScreen.X);
                int ny = _dragStartFormLoc.Y + (cur.Y - _dragStartScreen.Y);

                Rectangle wa = GetWorkingAreaForPoint(cur);
                int minX = wa.Left;
                int maxX = Math.Max(wa.Left, wa.Right - this.Width);
                int minY = wa.Top;
                int maxY = Math.Max(wa.Top, wa.Bottom - this.Height);
                nx = Math.Max(minX, Math.Min(maxX, nx));
                ny = Math.Max(minY, Math.Min(maxY, ny));

                if (nx != _targetBounds.X || ny != _targetBounds.Y)
                {
                    _targetBounds = new Rectangle(nx, ny, this.Width, this.Height);
                    if (this.IsHandleCreated)
                    {
                        OverlayNative.SetWindowPos(
                            this.Handle,
                            OverlayNative.HWND_TOPMOST,
                            nx,
                            ny,
                            0,
                            0,
                            OverlayNative.SWP_NOSIZE | OverlayNative.SWP_NOACTIVATE);
                    }
                    if (_onMoved != null)
                    {
                        _onMoved(_cornerIndex, new Point(nx, ny), false);
                    }
                }
                return;
            }

            bool inGrip = GetGripRect().Contains(e.Location);
            bool inClose = GetCloseRect().Contains(e.Location);
            bool hoverChanged = (inGrip != _hoverGrip) || (inClose != _hoverClose);
            _hoverGrip = inGrip;
            _hoverClose = inClose;

            if (inGrip)
            {
                this.Cursor = Cursors.SizeAll;
                UpdateToolTipText("Trascina per spostare il pulsante STOP");
            }
            else if (inClose)
            {
                this.Cursor = _canClose ? Cursors.Hand : Cursors.No;
                UpdateToolTipText(_canClose
                    ? "Nascondi questo pulsante STOP"
                    : "Almeno un pulsante STOP deve restare attivo");
            }
            else
            {
                this.Cursor = Cursors.Hand;
                UpdateToolTipText("Clicca o premi ESC per arrestare l'automazione AI");
            }

            if (hoverChanged)
            {
                this.Invalidate();
            }
        }

        private void FinishDrag()
        {
            if (!_isDragging) return;
            _isDragging = false;
            try
            {
                if (this.Capture)
                {
                    this.Capture = false;
                }
            }
            catch
            {
            }
            this.Cursor = Cursors.Hand;
            if (_onMoved != null)
            {
                _onMoved(_cornerIndex, new Point(_targetBounds.X, _targetBounds.Y), true);
            }
        }

        private void OnCornerMouseUp(object sender, MouseEventArgs e)
        {
            if (_isDragging)
            {
                FinishDrag();
            }
        }

        private void OnCornerMouseCaptureChanged(object sender, EventArgs e)
        {
            if (_isDragging && !this.Capture)
            {
                FinishDrag();
            }
        }

        private void OnCornerMouseLeave(object sender, EventArgs e)
        {
            if (!_isDragging && (_hoverGrip || _hoverClose))
            {
                _hoverGrip = false;
                _hoverClose = false;
                this.Invalidate();
            }
        }

        public void SetCanClose(bool canClose)
        {
            if (_canClose == canClose) return;
            _canClose = canClose;
            if (_canClose && _lastCloseHintActive)
            {
                _lastCloseHintActive = false;
                _hintTimer.Stop();
            }
            this.Invalidate();
        }

        public void SetStoppedAppearance(bool stopped)
        {
            if (_stoppedMode == stopped) return;
            _stoppedMode = stopped;
            this.BackColor = stopped ? StoppedBackColor : ActiveBackColor;
            this.Invalidate();
        }

        public void SetAppLabel(string label)
        {
            string effective = string.IsNullOrWhiteSpace(label) ? "Programmi in uso AI" : label.Trim();
            if (string.Equals(_appLabel, effective, StringComparison.Ordinal)) return;
            _appLabel = effective;
            this.Invalidate();
        }

        public void ShowAtBounds(Rectangle bounds)
        {
            if (!this.IsHandleCreated)
            {
                this.CreateHandle();
            }
            bool boundsChanged = (_targetBounds != bounds);
            _targetBounds = bounds;
            if (!_currentlyShown || boundsChanged)
            {
                this.Bounds = bounds;
                OverlayNative.SetWindowPos(
                    this.Handle,
                    OverlayNative.HWND_TOPMOST,
                    bounds.X,
                    bounds.Y,
                    bounds.Width,
                    bounds.Height,
                    OverlayNative.SWP_NOACTIVATE);
                if (!_currentlyShown)
                {
                    OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_SHOWNOACTIVATE);
                    _currentlyShown = true;
                }
            }
        }

        public void HideOverlay()
        {
            if (_isDragging)
            {
                _isDragging = false;
                try { if (this.Capture) this.Capture = false; } catch { }
            }
            if (!_currentlyShown) return;
            _currentlyShown = false;
            _hoverGrip = false;
            _hoverClose = false;
            if (this.IsHandleCreated)
            {
                OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_HIDE);
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;

            Rectangle gripRect = GetGripRect();
            Rectangle closeRect = GetCloseRect();
            Rectangle stopRect = GetStopRect();

            if (_hoverGrip || _isDragging)
            {
                using (SolidBrush gb = new SolidBrush(GripHoverBackColor))
                {
                    g.FillRectangle(gb, gripRect);
                }
            }

            if (_hoverClose && _canClose)
            {
                using (SolidBrush cb = new SolidBrush(CloseHoverBackColor))
                {
                    g.FillRectangle(cb, closeRect);
                }
            }

            // Subtle vertical dividers for drag handle and close button
            using (Pen divPen = new Pen(DividerColor, 1f))
            {
                g.DrawLine(divPen, gripRect.Right, 8, gripRect.Right, this.Height - 9);
                g.DrawLine(divPen, closeRect.Left, 8, closeRect.Left, this.Height - 9);
            }

            // Paint 6-dot drag grip (2 columns x 3 rows)
            Color dotColor = (_hoverGrip || _isDragging) ? Color.White : Color.FromArgb(220, 255, 255, 255);
            using (SolidBrush dotBrush = new SolidBrush(dotColor))
            {
                int centerX = gripRect.Left + (gripRect.Width / 2);
                int centerY = gripRect.Top + (gripRect.Height / 2);
                int[] dx = new int[] { -4, 2 };
                int[] dy = new int[] { -8, -1, 6 };
                for (int r = 0; r < dy.Length; r++)
                {
                    for (int c = 0; c < dx.Length; c++)
                    {
                        g.FillEllipse(dotBrush, centerX + dx[c], centerY + dy[r], 3, 3);
                    }
                }
            }

            // Paint close '×' button (dimmed if last remaining visible button)
            Color xColor = _canClose ? Color.White : CloseDisabledColor;
            using (Pen xPen = new Pen(xColor, _canClose ? 2f : 1.5f))
            {
                int cx = closeRect.Left + (closeRect.Width / 2);
                int cy = closeRect.Top + (closeRect.Height / 2);
                int half = 4;
                g.DrawLine(xPen, cx - half, cy - half, cx + half, cy + half);
                g.DrawLine(xPen, cx + half, cy - half, cx - half, cy + half);
            }

            // Outer border
            Color borderColor = _stoppedMode ? StoppedBorderColor : ActiveBorderColor;
            using (Pen borderPen = new Pen(borderColor, 2f))
            {
                g.DrawRectangle(borderPen, 1, 1, this.Width - 3, this.Height - 3);
            }

            // Center label (2 lines in active mode; single line in stopped / lock-hint mode)
            if (_stoppedMode)
            {
                TextRenderer.DrawText(
                    g,
                    "\U0001F6D1 ARRESTATO",
                    _textFont,
                    stopRect,
                    Color.White,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix);
            }
            else if (_lastCloseHintActive && !_canClose)
            {
                TextRenderer.DrawText(
                    g,
                    "Min. 1 STOP attivo",
                    _hintFont,
                    stopRect,
                    Color.White,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix);
            }
            else
            {
                int innerLeft = stopRect.Left + 4;
                int innerWidth = Math.Max(1, stopRect.Width - 8);
                Rectangle topRect = new Rectangle(innerLeft, 12, innerWidth, 21);
                Rectangle bottomRect = new Rectangle(innerLeft, 37, innerWidth, 27);

                TextRenderer.DrawText(
                    g,
                    _appLabel,
                    _subTextFont,
                    topRect,
                    SubTextColor,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);

                TextRenderer.DrawText(
                    g,
                    "\u25A0 ARRESTA (ESC)",
                    _textFont,
                    bottomRect,
                    Color.White,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);
            }
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == OverlayNative.WM_MOUSEACTIVATE)
            {
                m.Result = (IntPtr)OverlayNative.MA_NOACTIVATE;
                return;
            }
            base.WndProc(ref m);
        }

        protected override void SetVisibleCore(bool value)
        {
            if (!this.IsHandleCreated)
            {
                CreateHandle();
                base.SetVisibleCore(false);
                return;
            }
            base.SetVisibleCore(value);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (_hintTimer != null)
                {
                    _hintTimer.Stop();
                    _hintTimer.Dispose();
                }
                if (_toolTip != null)
                {
                    _toolTip.Dispose();
                }
                if (_textFont != null)
                {
                    _textFont.Dispose();
                }
                if (_subTextFont != null)
                {
                    _subTextFont.Dispose();
                }
                if (_hintFont != null)
                {
                    _hintFont.Dispose();
                }
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class CentralOverlayForm : Form
    {
        private readonly Font _textFont;
        private bool _currentlyShown = false;
        private Rectangle _targetBounds;

        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= OverlayNative.WS_EX_LAYERED |
                              OverlayNative.WS_EX_TRANSPARENT |
                              OverlayNative.WS_EX_TOPMOST |
                              OverlayNative.WS_EX_NOACTIVATE |
                              OverlayNative.WS_EX_TOOLWINDOW;
                return cp;
            }
        }

        public CentralOverlayForm()
        {
            _textFont = new Font("Segoe UI", 13f, FontStyle.Bold);

            this.Text = "AI Controllo PC Temporaneo";
            this.FormBorderStyle = FormBorderStyle.None;
            // Do NOT set this.TopMost = true (same WinForms CreateHandle activation bug as PanicCornerForm).
            // WS_EX_TOPMOST is already set in CreateParams and enforced with SWP_NOACTIVATE in ShowAtBounds.
            this.ShowInTaskbar = false;
            this.StartPosition = FormStartPosition.Manual;
            this.AutoScaleMode = AutoScaleMode.None;
            this.DoubleBuffered = true;
            this.BackColor = Color.FromArgb(24, 24, 27);
            this.Opacity = 0.82;
            this.Size = new Size(580, 72);
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            try
            {
                OverlayNative.SetLayeredWindowAttributes(this.Handle, 0, 210, OverlayNative.LWA_ALPHA);
            }
            catch
            {
            }
        }

        public void ShowAtBounds(Rectangle bounds)
        {
            if (!this.IsHandleCreated)
            {
                this.CreateHandle();
            }
            bool boundsChanged = (_targetBounds != bounds);
            _targetBounds = bounds;
            if (!_currentlyShown || boundsChanged)
            {
                this.Bounds = bounds;
                OverlayNative.SetWindowPos(
                    this.Handle,
                    OverlayNative.HWND_TOPMOST,
                    bounds.X,
                    bounds.Y,
                    bounds.Width,
                    bounds.Height,
                    OverlayNative.SWP_NOACTIVATE);
                if (!_currentlyShown)
                {
                    OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_SHOWNOACTIVATE);
                    _currentlyShown = true;
                }
            }
        }

        public void HideOverlay()
        {
            if (!_currentlyShown) return;
            _currentlyShown = false;
            if (this.IsHandleCreated)
            {
                OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_HIDE);
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            using (Pen borderPen = new Pen(Color.FromArgb(239, 68, 68), 2.5f))
            {
                e.Graphics.DrawRectangle(borderPen, 1, 1, this.Width - 3, this.Height - 3);
            }
            Rectangle textRect = new Rectangle(12, 6, this.Width - 24, this.Height - 12);
            TextRenderer.DrawText(
                e.Graphics,
                "\U0001F916 Controllo PC temporaneo \u2014 Premi ESC per interrompere",
                _textFont,
                textRect,
                Color.FromArgb(250, 250, 250),
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == OverlayNative.WM_NCHITTEST)
            {
                m.Result = (IntPtr)OverlayNative.HTTRANSPARENT;
                return;
            }
            if (m.Msg == OverlayNative.WM_MOUSEACTIVATE)
            {
                m.Result = (IntPtr)OverlayNative.MA_NOACTIVATE;
                return;
            }
            base.WndProc(ref m);
        }

        protected override void SetVisibleCore(bool value)
        {
            if (!this.IsHandleCreated)
            {
                CreateHandle();
                base.SetVisibleCore(false);
                return;
            }
            base.SetVisibleCore(value);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && _textFont != null)
            {
                _textFont.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class GhostCursorForm : Form
    {
        private const int FORM_SIZE = 88;
        private const int HOTSPOT_X = 44;
        private const int HOTSPOT_Y = 44;

        private const double FADE_IN_MS = 110.0;
        private const double CLICK_PRESS_MS = 140.0;
        private const double RIPPLE_DURATION_MS = 320.0;
        private const double IDLE_HOLD_MS = 1200.0;
        private const double FADE_OUT_MS = 300.0;

        private static readonly PointF[] ArrowBasePolygon = new PointF[]
        {
            new PointF(0f, 0f),
            new PointF(0f, 23f),
            new PointF(5.5f, 18.0f),
            new PointF(9.8f, 26.5f),
            new PointF(13.2f, 24.9f),
            new PointF(9.0f, 16.5f),
            new PointF(16.5f, 16.5f)
        };

        private readonly System.Windows.Forms.Timer _animTimer;
        private readonly Stopwatch _clock = Stopwatch.StartNew();
        private Bitmap _frameBmp;

        private bool _currentlyShown = false;
        private bool _temporarilyOccluded = false;
        private bool _hasRenderedStaticFrame = false;

        private IntPtr _targetHwnd = IntPtr.Zero;
        private int _clickKind = 1;

        private double _fromX = 0.0;
        private double _fromY = 0.0;
        private double _ctrlX = 0.0;
        private double _ctrlY = 0.0;
        private double _toX = 0.0;
        private double _toY = 0.0;
        private double _curX = 0.0;
        private double _curY = 0.0;

        private double _glideStartMs = 0.0;
        private double _glideDurationMs = 0.0;
        private bool _isGliding = false;

        private double _fadeInStartMs = -10000.0;
        private double _clickStartMs = -10000.0;
        private double _arrivedAtMs = 0.0;
        private bool _hasArrived = false;

        private int _left = 0;
        private int _top = 0;

        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= OverlayNative.WS_EX_LAYERED |
                              OverlayNative.WS_EX_TRANSPARENT |
                              OverlayNative.WS_EX_TOPMOST |
                              OverlayNative.WS_EX_NOACTIVATE |
                              OverlayNative.WS_EX_TOOLWINDOW;
                return cp;
            }
        }

        public GhostCursorForm()
        {
            this.Text = "AI Ghost Cursor";
            this.FormBorderStyle = FormBorderStyle.None;
            this.ShowInTaskbar = false;
            this.StartPosition = FormStartPosition.Manual;
            this.AutoScaleMode = AutoScaleMode.None;
            this.Size = new Size(FORM_SIZE, FORM_SIZE);

            _frameBmp = new Bitmap(FORM_SIZE, FORM_SIZE, PixelFormat.Format32bppPArgb);

            _animTimer = new System.Windows.Forms.Timer();
            _animTimer.Interval = 16;
            _animTimer.Tick += OnAnimTick;
        }

        public void MoveToAndClick(int screenX, int screenY, int kind, IntPtr targetHwnd)
        {
            if (!this.IsHandleCreated)
            {
                this.CreateHandle();
            }

            if (!OverlayNative.IsTargetPointVisibleOnScreen(targetHwnd, screenX, screenY, this.Handle))
            {
                HideCursor();
                return;
            }

            double nowMs = _clock.Elapsed.TotalMilliseconds;
            IntPtr resolvedRoot = OverlayNative.ResolveRootHwnd(targetHwnd);
            bool freshSpawn = (!_currentlyShown || _temporarilyOccluded || resolvedRoot != _targetHwnd);

            _targetHwnd = resolvedRoot;
            _clickKind = kind;
            _temporarilyOccluded = false;

            OverlayNative.WIN_RECT winRc;
            bool hasWinRc = OverlayNative.GetWindowRect(_targetHwnd, out winRc);

            if (freshSpawn)
            {
                int startX = screenX + 28;
                int startY = screenY + 22;
                if (hasWinRc && winRc.Right - winRc.Left > 20 && winRc.Bottom - winRc.Top > 20)
                {
                    if (startX > winRc.Right - 8) startX = Math.Max(winRc.Left + 8, screenX - 28);
                    if (startY > winRc.Bottom - 8) startY = Math.Max(winRc.Top + 8, screenY - 22);
                    startX = Math.Max(winRc.Left + 6, Math.Min(winRc.Right - 6, startX));
                    startY = Math.Max(winRc.Top + 6, Math.Min(winRc.Bottom - 6, startY));
                }
                _fromX = startX;
                _fromY = startY;
                _curX = startX;
                _curY = startY;
                _fadeInStartMs = nowMs;
            }
            else
            {
                _fromX = _curX;
                _fromY = _curY;
            }

            _toX = screenX;
            _toY = screenY;

            double dx = _toX - _fromX;
            double dy = _toY - _fromY;
            double dist = Math.Sqrt(dx * dx + dy * dy);

            if (dist <= 3.0)
            {
                _curX = _toX;
                _curY = _toY;
                _ctrlX = _toX;
                _ctrlY = _toY;
                _glideDurationMs = 0.0;
                _isGliding = false;
                _hasArrived = true;
                _arrivedAtMs = nowMs;
                _clickStartMs = nowMs;
            }
            else
            {
                double dur = freshSpawn ? 125.0 : (95.0 + Math.Sqrt(dist) * 6.5);
                if (dur < 95.0) dur = 95.0;
                if (dur > 230.0) dur = 230.0;

                double midX = (_fromX + _toX) * 0.5;
                double midY = (_fromY + _toY) * 0.5;
                if (dist > 40.0)
                {
                    double arc = dist * 0.08;
                    if (arc < 4.0) arc = 4.0;
                    if (arc > 18.0) arc = 18.0;
                    double nx = -dy / dist;
                    double ny = dx / dist;
                    midX += nx * arc;
                    midY += ny * arc;
                    if (hasWinRc && winRc.Right - winRc.Left > 20 && winRc.Bottom - winRc.Top > 20)
                    {
                        midX = Math.Max(winRc.Left + 6, Math.Min(winRc.Right - 6, midX));
                        midY = Math.Max(winRc.Top + 6, Math.Min(winRc.Bottom - 6, midY));
                    }
                }

                _ctrlX = midX;
                _ctrlY = midY;
                _glideStartMs = nowMs;
                _glideDurationMs = dur;
                _isGliding = true;
                _hasArrived = false;
            }

            _left = (int)Math.Round(_curX) - HOTSPOT_X;
            _top = (int)Math.Round(_curY) - HOTSPOT_Y;
            _hasRenderedStaticFrame = false;

            byte initAlpha = freshSpawn ? (byte)45 : (byte)255;
            float initRipple = _hasArrived ? 0.01f : -1f;
            RenderLayeredFrame(initAlpha, 1.0f, initRipple, _clickKind);

            OverlayNative.SetWindowPos(
                this.Handle,
                OverlayNative.HWND_TOPMOST,
                _left,
                _top,
                FORM_SIZE,
                FORM_SIZE,
                OverlayNative.SWP_NOSIZE | OverlayNative.SWP_NOACTIVATE);

            if (!_currentlyShown)
            {
                OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_SHOWNOACTIVATE);
                _currentlyShown = true;
            }
            _animTimer.Start();
        }

        public void HideCursor()
        {
            _animTimer.Stop();
            _isGliding = false;
            _hasArrived = false;
            _temporarilyOccluded = false;
            _hasRenderedStaticFrame = false;
            if (!_currentlyShown) return;
            _currentlyShown = false;
            if (this.IsHandleCreated)
            {
                OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_HIDE);
            }
        }

        public void HidePulse()
        {
            HideCursor();
        }

        private void OnAnimTick(object sender, EventArgs e)
        {
            if (!_currentlyShown && !_temporarilyOccluded)
            {
                _animTimer.Stop();
                return;
            }

            int destX = (int)Math.Round(_toX);
            int destY = (int)Math.Round(_toY);
            if (!OverlayNative.IsTargetPointVisibleOnScreen(_targetHwnd, destX, destY, this.Handle))
            {
                HideCursor();
                return;
            }

            double nowMs = _clock.Elapsed.TotalMilliseconds;

            if (_isGliding)
            {
                double t = _glideDurationMs > 0.0 ? (nowMs - _glideStartMs) / _glideDurationMs : 1.0;
                if (t >= 1.0)
                {
                    t = 1.0;
                    _curX = _toX;
                    _curY = _toY;
                    _isGliding = false;
                    _hasArrived = true;
                    _arrivedAtMs = nowMs;
                    _clickStartMs = nowMs;
                }
                else
                {
                    if (t < 0.0) t = 0.0;
                    // Quintic smootherstep: smooth acceleration from 0, peak at 0.5, smooth deceleration to 0
                    double u = t * t * t * (t * (t * 6.0 - 15.0) + 10.0);
                    double oneMinusU = 1.0 - u;
                    _curX = (oneMinusU * oneMinusU * _fromX) + (2.0 * oneMinusU * u * _ctrlX) + (u * u * _toX);
                    _curY = (oneMinusU * oneMinusU * _fromY) + (2.0 * oneMinusU * u * _ctrlY) + (u * u * _toY);
                }
            }

            int tipX = (int)Math.Round(_curX);
            int tipY = (int)Math.Round(_curY);
            if (!OverlayNative.IsTargetPointVisibleOnScreen(_targetHwnd, tipX, tipY, this.Handle))
            {
                if (_currentlyShown)
                {
                    OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_HIDE);
                    _currentlyShown = false;
                    _temporarilyOccluded = true;
                }
                return;
            }

            if (_temporarilyOccluded)
            {
                _temporarilyOccluded = false;
                OverlayNative.ShowWindow(this.Handle, OverlayNative.SW_SHOWNOACTIVATE);
                _currentlyShown = true;
                _hasRenderedStaticFrame = false;
            }

            // Compute fade-in and fade-out alpha
            double alphaF = 1.0;
            double fadeInElapsed = nowMs - _fadeInStartMs;
            if (fadeInElapsed >= 0.0 && fadeInElapsed < FADE_IN_MS)
            {
                alphaF = Math.Min(alphaF, fadeInElapsed / FADE_IN_MS);
            }

            if (_hasArrived)
            {
                double idleElapsed = nowMs - _arrivedAtMs;
                if (idleElapsed >= IDLE_HOLD_MS + FADE_OUT_MS)
                {
                    HideCursor();
                    return;
                }
                if (idleElapsed > IDLE_HOLD_MS)
                {
                    double fadeOutProgress = (idleElapsed - IDLE_HOLD_MS) / FADE_OUT_MS;
                    alphaF = Math.Min(alphaF, Math.Max(0.0, 1.0 - fadeOutProgress));
                }
            }

            byte alpha = (byte)Math.Max(0, Math.Min(255, (int)Math.Round(alphaF * 255.0)));

            // Compute click micro-press scale and ripple progress
            float scale = 1.0f;
            float rippleProgress = -1f;
            if (_hasArrived)
            {
                double clickElapsed = nowMs - _clickStartMs;
                if (clickElapsed >= 0.0 && clickElapsed < CLICK_PRESS_MS)
                {
                    double half = CLICK_PRESS_MS * 0.4;
                    if (clickElapsed < half)
                    {
                        scale = 1.0f - (float)(0.14 * (clickElapsed / half));
                    }
                    else
                    {
                        scale = 0.86f + (float)(0.14 * ((clickElapsed - half) / (CLICK_PRESS_MS - half)));
                    }
                }
                if (clickElapsed >= 0.0 && clickElapsed < RIPPLE_DURATION_MS)
                {
                    rippleProgress = (float)(clickElapsed / RIPPLE_DURATION_MS);
                }
            }

            _left = tipX - HOTSPOT_X;
            _top = tipY - HOTSPOT_Y;

            bool isPureStaticFrame = (alpha == 255 && rippleProgress < 0f && Math.Abs(scale - 1.0f) < 0.001f);
            if (isPureStaticFrame && _hasRenderedStaticFrame)
            {
                // Fast path during pure glide / idle hold: zero GDI+ redraw, move layered window only
                OverlayNative.SetWindowPos(
                    this.Handle,
                    OverlayNative.HWND_TOPMOST,
                    _left,
                    _top,
                    FORM_SIZE,
                    FORM_SIZE,
                    OverlayNative.SWP_NOSIZE | OverlayNative.SWP_NOACTIVATE);
                return;
            }

            RenderLayeredFrame(alpha, scale, rippleProgress, _clickKind);
            _hasRenderedStaticFrame = isPureStaticFrame;
        }

        private void RenderLayeredFrame(byte alpha, float scale, float rippleProgress, int rippleKind)
        {
            if (!this.IsHandleCreated || this.IsDisposed || _frameBmp == null) return;

            IntPtr screenDc = IntPtr.Zero;
            IntPtr memDc = IntPtr.Zero;
            IntPtr hBitmap = IntPtr.Zero;
            IntPtr oldBitmap = IntPtr.Zero;

            try
            {
                using (Graphics g = Graphics.FromImage(_frameBmp))
                {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    g.Clear(Color.Transparent);

                    // 1. Subtle click ripple under the arrow tip on arrival
                    if (rippleProgress >= 0f && rippleProgress < 1f)
                    {
                        Color baseColor = (rippleKind == 5)
                            ? Color.FromArgb(13, 148, 136)   // Teal: Synthetic Pointer L1.5
                            : ((rippleKind == 3 || rippleKind == 4)
                                ? Color.FromArgb(217, 119, 6) // Amber: Right-click / Type
                                : Color.FromArgb(37, 99, 235)); // Blue: UIA / Left click

                        float inv = Math.Max(0f, 1.0f - rippleProgress);
                        int ringAlpha = Math.Max(10, Math.Min(210, (int)(inv * 210f)));
                        int haloAlpha = Math.Max(6, Math.Min(70, (int)(inv * 70f)));
                        float radius = 6f + (rippleProgress * 20f);

                        using (Pen haloPen = new Pen(Color.FromArgb(haloAlpha, baseColor.R, baseColor.G, baseColor.B), 5.5f))
                        {
                            g.DrawEllipse(haloPen, HOTSPOT_X - radius, HOTSPOT_Y - radius, radius * 2f, radius * 2f);
                        }
                        using (Pen ringPen = new Pen(Color.FromArgb(ringAlpha, baseColor.R, baseColor.G, baseColor.B), 2.4f))
                        {
                            g.DrawEllipse(ringPen, HOTSPOT_X - radius, HOTSPOT_Y - radius, radius * 2f, radius * 2f);
                        }
                        if (rippleKind == 2 || rippleKind == 5)
                        {
                            float innerR = Math.Max(3.5f, radius * 0.55f);
                            using (Pen innerPen = new Pen(Color.FromArgb(ringAlpha, baseColor.R, baseColor.G, baseColor.B), 1.6f))
                            {
                                g.DrawEllipse(innerPen, HOTSPOT_X - innerR, HOTSPOT_Y - innerR, innerR * 2f, innerR * 2f);
                            }
                        }
                    }

                    // 2. Crisp black artificial arrow pointer with white border & soft drop shadow
                    PointF[] pts = new PointF[ArrowBasePolygon.Length];
                    PointF[] shadowPts = new PointF[ArrowBasePolygon.Length];
                    for (int i = 0; i < ArrowBasePolygon.Length; i++)
                    {
                        float px = HOTSPOT_X + (ArrowBasePolygon[i].X * scale);
                        float py = HOTSPOT_Y + (ArrowBasePolygon[i].Y * scale);
                        pts[i] = new PointF(px, py);
                        shadowPts[i] = new PointF(px + 1.5f, py + 2.0f);
                    }

                    using (SolidBrush shadowBrush = new SolidBrush(Color.FromArgb(85, 0, 0, 0)))
                    {
                        g.FillPolygon(shadowBrush, shadowPts);
                    }
                    using (Pen whiteBorder = new Pen(Color.White, 2.8f))
                    {
                        whiteBorder.LineJoin = LineJoin.Round;
                        whiteBorder.StartCap = LineCap.Round;
                        whiteBorder.EndCap = LineCap.Round;
                        g.DrawPolygon(whiteBorder, pts);
                    }
                    using (SolidBrush arrowFill = new SolidBrush(Color.FromArgb(245, 15, 15, 20)))
                    {
                        g.FillPolygon(arrowFill, pts);
                    }
                }

                screenDc = OverlayNative.GetDC(IntPtr.Zero);
                memDc = OverlayNative.CreateCompatibleDC(screenDc);
                hBitmap = _frameBmp.GetHbitmap(Color.FromArgb(0));
                oldBitmap = OverlayNative.SelectObject(memDc, hBitmap);

                OverlayNative.WIN_SIZE size = new OverlayNative.WIN_SIZE(FORM_SIZE, FORM_SIZE);
                OverlayNative.WIN_POINT pointSource = new OverlayNative.WIN_POINT(0, 0);
                OverlayNative.WIN_POINT topPos = new OverlayNative.WIN_POINT(_left, _top);
                OverlayNative.BLENDFUNCTION blend = new OverlayNative.BLENDFUNCTION();
                blend.BlendOp = OverlayNative.AC_SRC_OVER;
                blend.BlendFlags = 0;
                blend.SourceConstantAlpha = alpha;
                blend.AlphaFormat = OverlayNative.AC_SRC_ALPHA;

                OverlayNative.UpdateLayeredWindow(
                    this.Handle,
                    screenDc,
                    ref topPos,
                    ref size,
                    memDc,
                    ref pointSource,
                    0,
                    ref blend,
                    OverlayNative.ULW_ALPHA);
            }
            catch
            {
            }
            finally
            {
                if (memDc != IntPtr.Zero && oldBitmap != IntPtr.Zero)
                {
                    try { OverlayNative.SelectObject(memDc, oldBitmap); } catch { }
                }
                if (hBitmap != IntPtr.Zero)
                {
                    try { OverlayNative.DeleteObject(hBitmap); } catch { }
                }
                if (memDc != IntPtr.Zero)
                {
                    try { OverlayNative.DeleteDC(memDc); } catch { }
                }
                if (screenDc != IntPtr.Zero)
                {
                    try { OverlayNative.ReleaseDC(IntPtr.Zero, screenDc); } catch { }
                }
            }
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == OverlayNative.WM_NCHITTEST)
            {
                m.Result = (IntPtr)OverlayNative.HTTRANSPARENT;
                return;
            }
            if (m.Msg == OverlayNative.WM_MOUSEACTIVATE)
            {
                m.Result = (IntPtr)OverlayNative.MA_NOACTIVATE;
                return;
            }
            base.WndProc(ref m);
        }

        protected override void SetVisibleCore(bool value)
        {
            if (!this.IsHandleCreated)
            {
                CreateHandle();
                base.SetVisibleCore(false);
                return;
            }
            base.SetVisibleCore(value);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (_animTimer != null)
                {
                    _animTimer.Stop();
                    _animTimer.Dispose();
                }
                if (_frameBmp != null)
                {
                    _frameBmp.Dispose();
                    _frameBmp = null;
                }
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class StopOverlayForm : Form
    {
        public const string SHARED_MMF_NAME = "Local\\AntigravityComputerUseSharedState";
        public const string OVERLAY_RECTS_MMF_NAME = "Local\\AntigravityComputerUseOverlayRects";
        public const string SHARED_STOP_EVENT_NAME = "Local\\AntigravityComputerUseStopEvent";
        public const string SHARED_STATE_EVENT_NAME = "Local\\AntigravityComputerUseStateEvent";

        private const int SHARED_MMF_SIZE = 256;
        private const int MMF_OFFSET_STATE = 0;
        private const int MMF_OFFSET_SUPPRESS_ESC = 4;
        private const int MMF_OFFSET_STOP_REQUESTED = 8;
        private const int MMF_OFFSET_WORKER_PID = 12;
        private const int MMF_OFFSET_LAST_ACTIVE_TICKS = 16;
        private const int MMF_OFFSET_KILL_WORKER = 24;
        private const int MMF_OFFSET_VISUAL_LEVEL = 28;
        private const int MMF_OFFSET_APP_LABEL_LEN = 32;
        private const int MMF_OFFSET_APP_LABEL_BYTES = 36;
        private const int MMF_APP_LABEL_MAX_BYTES = 96;
        private const int MMF_OFFSET_GHOST_SEQ = 132;
        private const int MMF_OFFSET_GHOST_X = 136;
        private const int MMF_OFFSET_GHOST_Y = 140;
        private const int MMF_OFFSET_GHOST_KIND = 144;
        private const int MMF_OFFSET_GHOST_TICKS = 148;
        private const int MMF_OFFSET_STOP_SEQ = 156;
        private const int MMF_OFFSET_GHOST_HWND = 160;
        private const string DEFAULT_APP_LABEL = "Programmi in uso AI";

        private const int CORNER_WIDTH = 280;
        private const int CORNER_HEIGHT = 76;
        private const int CORNER_MARGIN = 14;
        private const int TOP_CORNER_OFFSET_Y = 60;
        private const int CENTRAL_WIDTH = 580;
        private const int CENTRAL_HEIGHT = 72;
        private const double INACTIVITY_AUTOHIDE_MS = 7000.0;
        private const double STOPPED_FEEDBACK_MS = 1500.0;
        private const double STOPPED_TRAY_AUTORESET_MS = 4000.0;

        private static readonly string[] CornerIds = new string[]
        {
            "top-left",
            "top-right",
            "bottom-left",
            "bottom-right"
        };

        private static readonly string[] CornerMenuLabels = new string[]
        {
            "Alto sinistra (top-left)",
            "Alto destra (top-right)",
            "Basso sinistra (bottom-left)",
            "Basso destra (bottom-right)"
        };

        private readonly int _monitoredWorkerPid;
        private readonly bool _selfTestMode;

        private MemoryMappedFile _mmf;
        private MemoryMappedViewAccessor _view;
        private MemoryMappedFile _rectsMmf;
        private MemoryMappedViewAccessor _rectsView;
        private EventWaitHandle _stopEvent;
        private EventWaitHandle _stateEvent;
        private ManualResetEvent _exitEvent;
        private Thread _stateWaitThread;

        private CornerButtonConfig[] _cornerConfigs;
        private PanicCornerForm[] _cornerForms;
        private CentralOverlayForm _centralForm;
        private GhostCursorForm _ghostCursor = null;
        private bool _ghostCursorEnabled = true;
        private int _lastGhostSeq = 0;
        private NotifyIcon _trayIcon;
        private ContextMenuStrip _trayMenu;
        private ToolStripMenuItem[] _trayCornerItems;
        private System.Windows.Forms.Timer _pollTimer;

        private Icon _iconIdle;
        private Icon _iconActive;
        private Icon _iconStopped;

        private IntPtr _hookHandle = IntPtr.Zero;
        private OverlayNative.LowLevelKeyboardProc _hookDelegate;

        private bool _manualPinVisible = false;
        private bool _cornersVisible = false;
        private bool _exiting = false;
        private bool _trayPromotedOnce = false;
        private int _lastState = -1;
        private int _lastVisualLevel = -1;
        private string _lastAppLabel = DEFAULT_APP_LABEL;
        private DateTime _lastActiveUtc = DateTime.MinValue;
        private DateTime _stoppedFeedbackUntilUtc = DateTime.MinValue;
        private DateTime _stoppedTrayResetAtUtc = DateTime.MinValue;
        private DateTime _lastConfigFileWriteUtc = DateTime.MinValue;
        private DateTime _lastConfigCheckUtc = DateTime.MinValue;
        private Rectangle _lastWorkArea = Rectangle.Empty;

        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= OverlayNative.WS_EX_TOPMOST |
                              OverlayNative.WS_EX_TOOLWINDOW |
                              OverlayNative.WS_EX_NOACTIVATE;
                return cp;
            }
        }

        public StopOverlayForm(int monitoredWorkerPid, bool selfTestMode)
        {
            _monitoredWorkerPid = monitoredWorkerPid;
            _selfTestMode = selfTestMode;
            _exitEvent = new ManualResetEvent(false);

            this.Text = "AI Computer Use - Safety Host";
            this.FormBorderStyle = FormBorderStyle.None;
            this.ShowInTaskbar = false;
            this.AutoScaleMode = AutoScaleMode.None;
            this.Size = new Size(1, 1);
            this.Location = new Point(-32000, -32000);

            InitSharedIpc();
            InitIcons();
            LoadOverlayConfig();
            InitOverlayForms();
            InitTrayIcon();
            InstallGlobalKeyboardHook();

            if (!_selfTestMode)
            {
                StartStateEventWaiter();
            }

            _pollTimer = new System.Windows.Forms.Timer();
            _pollTimer.Interval = 20;
            _pollTimer.Tick += OnPollTimerTick;
            _pollTimer.Start();

            if (!_selfTestMode)
            {
                MaybeReloadOverlayConfigFromDisk();
            SyncOverlayFromIpc();
            }
        }

        private void InitSharedIpc()
        {
            try
            {
                _mmf = MemoryMappedFile.CreateOrOpen(SHARED_MMF_NAME, SHARED_MMF_SIZE, MemoryMappedFileAccess.ReadWrite);
                _view = _mmf.CreateViewAccessor(0, SHARED_MMF_SIZE, MemoryMappedFileAccess.ReadWrite);
                _rectsMmf = MemoryMappedFile.CreateOrOpen(OVERLAY_RECTS_MMF_NAME, 64, MemoryMappedFileAccess.ReadWrite);
                _rectsView = _rectsMmf.CreateViewAccessor(0, 64, MemoryMappedFileAccess.ReadWrite);
                _stopEvent = new EventWaitHandle(false, EventResetMode.ManualReset, SHARED_STOP_EVENT_NAME);
                _stateEvent = new EventWaitHandle(false, EventResetMode.AutoReset, SHARED_STATE_EVENT_NAME);
                ClearOverlayRects();
            }
            catch
            {
            }
        }

        private static Icon CreateStatusCircleIcon(Color fillColor, Color borderColor)
        {
            using (Bitmap bmp = new Bitmap(16, 16))
            {
                using (Graphics g = Graphics.FromImage(bmp))
                {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    g.Clear(Color.Transparent);
                    using (SolidBrush b = new SolidBrush(fillColor))
                    {
                        g.FillEllipse(b, 2, 2, 12, 12);
                    }
                    using (Pen p = new Pen(borderColor, 1.5f))
                    {
                        g.DrawEllipse(p, 2, 2, 12, 12);
                    }
                }
                IntPtr hIcon = bmp.GetHicon();
                Icon clone = (Icon)Icon.FromHandle(hIcon).Clone();
                OverlayNative.DestroyIcon(hIcon);
                return clone;
            }
        }

        private void InitIcons()
        {
            _iconIdle = CreateStatusCircleIcon(Color.FromArgb(34, 197, 94), Color.FromArgb(21, 128, 61));
            _iconActive = CreateStatusCircleIcon(Color.FromArgb(234, 179, 8), Color.FromArgb(161, 98, 7));
            _iconStopped = CreateStatusCircleIcon(Color.FromArgb(239, 68, 68), Color.FromArgb(185, 28, 28));
        }

        private void InitOverlayForms()
        {
            Action panicHandler = new Action(delegate
            {
                TriggerPanicStop("OVERLAY_BUTTON_CLICK");
            });

            Action<int, Point, bool> movedHandler = new Action<int, Point, bool>(HandleCornerMoved);
            Action<int> closeHandler = new Action<int>(HandleCornerCloseRequested);

            _cornerForms = new PanicCornerForm[4];
            for (int i = 0; i < 4; i++)
            {
                _cornerForms[i] = new PanicCornerForm(i, panicHandler, movedHandler, closeHandler);
                if (!this._selfTestMode)
                {
                    IntPtr unused = _cornerForms[i].Handle;
                }
            }
            UpdateCornersCanClose();

            _centralForm = new CentralOverlayForm();
            if (!this._selfTestMode)
            {
                IntPtr unusedCentral = _centralForm.Handle;
            }
        }

        private static Rectangle GetPrimaryWorkingArea()
        {
            if (Screen.PrimaryScreen != null)
            {
                return Screen.PrimaryScreen.WorkingArea;
            }
            return new Rectangle(0, 0, 1280, 800);
        }

        private static Rectangle GetWorkingAreaForPoint(Point pt)
        {
            try
            {
                Screen scr = Screen.FromPoint(pt);
                if (scr != null)
                {
                    return scr.WorkingArea;
                }
            }
            catch
            {
            }
            return GetPrimaryWorkingArea();
        }

        private static Point ClampPositionToWorkingArea(int x, int y, int width, int height)
        {
            Point probe = new Point(x + (width / 2), y + (height / 2));
            Rectangle wa = GetWorkingAreaForPoint(probe);
            int minX = wa.Left;
            int maxX = Math.Max(wa.Left, wa.Right - width);
            int minY = wa.Top;
            int maxY = Math.Max(wa.Top, wa.Bottom - height);
            int cx = Math.Max(minX, Math.Min(maxX, x));
            int cy = Math.Max(minY, Math.Min(maxY, y));
            return new Point(cx, cy);
        }

        private static CornerButtonConfig[] ComputeDefaultCornerConfigs(Rectangle wa)
        {
            int leftX = wa.Left + CORNER_MARGIN;
            int rightX = Math.Max(wa.Left + CORNER_MARGIN, wa.Right - CORNER_WIDTH - CORNER_MARGIN);
            int topY = Math.Min(Math.Max(wa.Top, wa.Bottom - CORNER_HEIGHT - CORNER_MARGIN), wa.Top + TOP_CORNER_OFFSET_Y);
            int bottomY = Math.Max(wa.Top + CORNER_MARGIN, wa.Bottom - CORNER_HEIGHT - CORNER_MARGIN);

            return new CornerButtonConfig[]
            {
                new CornerButtonConfig(CornerIds[0], leftX, topY, false),     // top-left (hidden by default, below titlebar)
                new CornerButtonConfig(CornerIds[1], rightX, topY, false),    // top-right (hidden by default, below close X)
                new CornerButtonConfig(CornerIds[2], leftX, bottomY, true),   // bottom-left (visible by default)
                new CornerButtonConfig(CornerIds[3], rightX, bottomY, true)   // bottom-right (visible by default)
            };
        }

        private static bool TryReadInt(Dictionary<string, object> dict, string key, out int value)
        {
            value = 0;
            if (dict == null || !dict.ContainsKey(key) || dict[key] == null) return false;
            try
            {
                value = Convert.ToInt32(dict[key], CultureInfo.InvariantCulture);
                return true;
            }
            catch
            {
                return false;
            }
        }

        private static bool TryReadBool(Dictionary<string, object> dict, string key, out bool value)
        {
            value = false;
            if (dict == null || !dict.ContainsKey(key) || dict[key] == null) return false;
            object raw = dict[key];
            if (raw is bool)
            {
                value = (bool)raw;
                return true;
            }
            bool parsed;
            if (bool.TryParse(raw.ToString(), out parsed))
            {
                value = parsed;
                return true;
            }
            return false;
        }

        private int CountVisibleCorners()
        {
            if (_cornerConfigs == null) return 0;
            int count = 0;
            for (int i = 0; i < _cornerConfigs.Length; i++)
            {
                if (_cornerConfigs[i] != null && _cornerConfigs[i].Visible)
                {
                    count++;
                }
            }
            return count;
        }

        private void EnsureAtLeastOneVisible()
        {
            if (_cornerConfigs == null || _cornerConfigs.Length < 4) return;
            if (CountVisibleCorners() == 0)
            {
                _cornerConfigs[3].Visible = true; // Safeguard: force bottom-right visible
            }
        }

        private void ClampAllCornerConfigs()
        {
            if (_cornerConfigs == null) return;
            for (int i = 0; i < _cornerConfigs.Length; i++)
            {
                if (_cornerConfigs[i] == null) continue;
                Point clamped = ClampPositionToWorkingArea(_cornerConfigs[i].X, _cornerConfigs[i].Y, CORNER_WIDTH, CORNER_HEIGHT);
                _cornerConfigs[i].X = clamped.X;
                _cornerConfigs[i].Y = clamped.Y;
            }
        }

        private void LoadOverlayConfig()
        {
            Rectangle wa = GetPrimaryWorkingArea();
            _cornerConfigs = ComputeDefaultCornerConfigs(wa);

            try
            {
                string cfgPath = ResolveConfigFilePath();
                if (!string.IsNullOrEmpty(cfgPath) && File.Exists(cfgPath))
                {
                    _lastConfigFileWriteUtc = File.GetLastWriteTimeUtc(cfgPath);
                    string json = File.ReadAllText(cfgPath, Encoding.UTF8);
                    if (!string.IsNullOrEmpty(json))
                    {
                        JavaScriptSerializer serializer = new JavaScriptSerializer();
                        Dictionary<string, object> root = serializer.Deserialize<Dictionary<string, object>>(json);
                        if (root != null)
                        {
                            Dictionary<string, object> sourceMap = root;
                            if (root.ContainsKey("corners") && root["corners"] is Dictionary<string, object>)
                            {
                                sourceMap = (Dictionary<string, object>)root["corners"];
                            }

                            for (int i = 0; i < CornerIds.Length; i++)
                            {
                                string id = CornerIds[i];
                                if (sourceMap.ContainsKey(id) && sourceMap[id] is Dictionary<string, object>)
                                {
                                    Dictionary<string, object> entry = (Dictionary<string, object>)sourceMap[id];
                                    int px;
                                    if (TryReadInt(entry, "x", out px))
                                    {
                                        _cornerConfigs[i].X = px;
                                    }
                                    int py;
                                    if (TryReadInt(entry, "y", out py))
                                    {
                                        _cornerConfigs[i].Y = py;
                                    }
                                    bool vis;
                                    if (TryReadBool(entry, "visible", out vis))
                                    {
                                        _cornerConfigs[i].Visible = vis;
                                    }
                                }
                            }
                        }
                    }
                }
            }
            catch
            {
            }

            ClampAllCornerConfigs();
            EnsureAtLeastOneVisible();
        }

        private void UpdateCornersCanClose()
        {
            if (_cornerForms == null) return;
            bool canClose = CountVisibleCorners() > 1;
            for (int i = 0; i < _cornerForms.Length; i++)
            {
                if (_cornerForms[i] != null)
                {
                    _cornerForms[i].SetCanClose(canClose);
                }
            }
        }

        private void UpdateTrayCornerMenuState()
        {
            if (_trayCornerItems == null || _cornerConfigs == null) return;
            int visibleCount = CountVisibleCorners();
            for (int i = 0; i < _trayCornerItems.Length && i < _cornerConfigs.Length; i++)
            {
                if (_trayCornerItems[i] != null)
                {
                    bool vis = _cornerConfigs[i].Visible;
                    _trayCornerItems[i].Checked = vis;
                    _trayCornerItems[i].Enabled = !(vis && visibleCount <= 1);
                }
            }
        }

        private void HandleCornerMoved(int index, Point newLoc, bool isFinal)
        {
            if (_cornerConfigs == null || index < 0 || index >= _cornerConfigs.Length) return;
            Point clamped = ClampPositionToWorkingArea(newLoc.X, newLoc.Y, CORNER_WIDTH, CORNER_HEIGHT);
            _cornerConfigs[index].X = clamped.X;
            _cornerConfigs[index].Y = clamped.Y;
            WriteCurrentOverlayRects();
            if (isFinal)
            {
                SaveOverlayPosition();
            }
        }

        private void HandleCornerCloseRequested(int index)
        {
            if (_cornerConfigs == null || index < 0 || index >= _cornerConfigs.Length) return;
            if (CountVisibleCorners() <= 1)
            {
                UpdateCornersCanClose();
                return;
            }

            _cornerConfigs[index].Visible = false;
            if (_cornerForms != null && index < _cornerForms.Length && _cornerForms[index] != null)
            {
                _cornerForms[index].HideOverlay();
            }

            UpdateCornersCanClose();
            UpdateTrayCornerMenuState();
            WriteCurrentOverlayRects();
            SaveOverlayPosition();
        }

        private void ToggleCornerVisibility(int index)
        {
            if (_cornerConfigs == null || index < 0 || index >= _cornerConfigs.Length) return;
            bool nextVisible = !_cornerConfigs[index].Visible;
            if (!nextVisible && CountVisibleCorners() <= 1)
            {
                UpdateCornersCanClose();
                UpdateTrayCornerMenuState();
                return;
            }

            _cornerConfigs[index].Visible = nextVisible;
            ClampAllCornerConfigs();
            EnsureAtLeastOneVisible();
            UpdateCornersCanClose();
            UpdateTrayCornerMenuState();

            if (_cornersVisible && _cornerForms != null && index < _cornerForms.Length && _cornerForms[index] != null)
            {
                if (_cornerConfigs[index].Visible)
                {
                    _cornerForms[index].ShowAtBounds(new Rectangle(_cornerConfigs[index].X, _cornerConfigs[index].Y, CORNER_WIDTH, CORNER_HEIGHT));
                }
                else
                {
                    _cornerForms[index].HideOverlay();
                }
            }

            WriteCurrentOverlayRects();
            SaveOverlayPosition();
        }

        private void ResetDefaultPositions()
        {
            _cornerConfigs = ComputeDefaultCornerConfigs(GetPrimaryWorkingArea());
            EnsureAtLeastOneVisible();
            UpdateCornersCanClose();
            UpdateTrayCornerMenuState();

            if (_cornersVisible && _cornerForms != null)
            {
                for (int i = 0; i < 4; i++)
                {
                    if (_cornerConfigs[i].Visible)
                    {
                        _cornerForms[i].ShowAtBounds(new Rectangle(_cornerConfigs[i].X, _cornerConfigs[i].Y, CORNER_WIDTH, CORNER_HEIGHT));
                    }
                    else
                    {
                        _cornerForms[i].HideOverlay();
                    }
                }
            }

            WriteCurrentOverlayRects();
            SaveOverlayPosition();
        }

        private static Rectangle ComputeCentralBounds(Rectangle wa)
        {
            int cx = wa.Left + Math.Max(0, (wa.Width - CENTRAL_WIDTH) / 2);
            int cy = wa.Top + Math.Max(0, (wa.Height - CENTRAL_HEIGHT) / 2);
            return new Rectangle(cx, cy, CENTRAL_WIDTH, CENTRAL_HEIGHT);
        }

        private void WriteCurrentOverlayRects()
        {
            if (_rectsView == null) return;
            try
            {
                for (int i = 0; i < 4; i++)
                {
                    int off = i * 16;
                    if (_cornersVisible && _cornerConfigs != null && i < _cornerConfigs.Length && _cornerConfigs[i].Visible)
                    {
                        int left = _cornerConfigs[i].X;
                        int top = _cornerConfigs[i].Y;
                        _rectsView.Write(off, left);
                        _rectsView.Write(off + 4, top);
                        _rectsView.Write(off + 8, left + CORNER_WIDTH);
                        _rectsView.Write(off + 12, top + CORNER_HEIGHT);
                    }
                    else
                    {
                        _rectsView.Write(off, 0);
                        _rectsView.Write(off + 4, 0);
                        _rectsView.Write(off + 8, 0);
                        _rectsView.Write(off + 12, 0);
                    }
                }
            }
            catch
            {
            }
        }

        private void ClearOverlayRects()
        {
            if (_rectsView == null) return;
            try
            {
                for (int i = 0; i < 16; i++)
                {
                    _rectsView.Write(i * 4, 0);
                }
            }
            catch
            {
            }
        }

        private void ShowCorners(bool stoppedAppearance)
        {
            if (_cornerForms == null || _cornerConfigs == null) return;
            Rectangle wa = GetPrimaryWorkingArea();
            bool waChanged = (wa != _lastWorkArea);
            _lastWorkArea = wa;

            if (waChanged)
            {
                ClampAllCornerConfigs();
            }
            EnsureAtLeastOneVisible();
            UpdateCornersCanClose();

            for (int i = 0; i < 4; i++)
            {
                if (_cornerConfigs[i].Visible)
                {
                    _cornerForms[i].SetStoppedAppearance(stoppedAppearance);
                    if (!_cornerForms[i].IsDragging)
                    {
                        Rectangle r = new Rectangle(_cornerConfigs[i].X, _cornerConfigs[i].Y, CORNER_WIDTH, CORNER_HEIGHT);
                        _cornerForms[i].ShowAtBounds(r);
                    }
                }
                else
                {
                    _cornerForms[i].HideOverlay();
                }
            }

            bool wasVisible = _cornersVisible;
            _cornersVisible = true;
            if (!wasVisible || waChanged)
            {
                WriteCurrentOverlayRects();
            }
        }

        private void HideCorners()
        {
            if (_cornerForms != null)
            {
                for (int i = 0; i < 4; i++)
                {
                    _cornerForms[i].HideOverlay();
                }
            }
            if (_cornersVisible)
            {
                _cornersVisible = false;
                ClearOverlayRects();
            }
        }

        private void ShowCentralOverlay(bool show)
        {
            if (_centralForm == null) return;
            if (show)
            {
                Rectangle wa = GetPrimaryWorkingArea();
                _centralForm.ShowAtBounds(ComputeCentralBounds(wa));
            }
            else
            {
                _centralForm.HideOverlay();
            }
        }

        public static string ResolveConfigFilePath()
        {
            string envUserDir = Environment.GetEnvironmentVariable("BACKOFFICE_USER_DIR");
            if (!string.IsNullOrEmpty(envUserDir) && Directory.Exists(envUserDir))
            {
                return Path.Combine(envUserDir, "config", "overlay_pos.json");
            }

            string envRoot = Environment.GetEnvironmentVariable("COMPUTER_USE_WORKSPACE_ROOT");
            if (!string.IsNullOrEmpty(envRoot) && Directory.Exists(envRoot))
            {
                return Path.Combine(envRoot, "utente", "config", "overlay_pos.json");
            }

            string dir = AppDomain.CurrentDomain.BaseDirectory;
            for (int i = 0; i < 8 && !string.IsNullOrEmpty(dir); i++)
            {
                string utenteDir = Path.Combine(dir, "utente");
                string agentsDir = Path.Combine(dir, ".agents");
                if (Directory.Exists(utenteDir) || Directory.Exists(agentsDir))
                {
                    return Path.Combine(dir, "utente", "config", "overlay_pos.json");
                }
                DirectoryInfo parent = Directory.GetParent(dir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                dir = parent != null ? parent.FullName : null;
            }

            string envEngineDir = Environment.GetEnvironmentVariable("BACKOFFICE_ENGINE_DIR");
            if (!string.IsNullOrEmpty(envEngineDir) && Directory.Exists(envEngineDir))
            {
                return Path.Combine(envEngineDir, "utente", "config", "overlay_pos.json");
            }
            return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "overlay_pos.json");
        }

        public void SaveOverlayPosition()
        {
            try
            {
                if (_cornerConfigs == null || _cornerConfigs.Length < 4)
                {
                    _cornerConfigs = ComputeDefaultCornerConfigs(GetPrimaryWorkingArea());
                }
                ClampAllCornerConfigs();
                EnsureAtLeastOneVisible();

                string cfgPath = ResolveConfigFilePath();
                string dir = Path.GetDirectoryName(cfgPath);
                if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
                {
                    Directory.CreateDirectory(dir);
                }

                StringBuilder sb = new StringBuilder();
                sb.AppendLine("{");
                for (int i = 0; i < 4; i++)
                {
                    CornerButtonConfig cfg = _cornerConfigs[i];
                    sb.Append("  \"");
                    sb.Append(cfg.Id);
                    sb.Append("\": { \"x\": ");
                    sb.Append(cfg.X.ToString(CultureInfo.InvariantCulture));
                    sb.Append(", \"y\": ");
                    sb.Append(cfg.Y.ToString(CultureInfo.InvariantCulture));
                    sb.Append(", \"visible\": ");
                    sb.Append(cfg.Visible ? "true" : "false");
                    sb.Append(" }");
                    if (i < 3)
                    {
                        sb.Append(",");
                    }
                    sb.AppendLine();
                }
                sb.Append("}");
                File.WriteAllText(cfgPath, sb.ToString(), new UTF8Encoding(false));
                _lastConfigFileWriteUtc = File.GetLastWriteTimeUtc(cfgPath);
            }
            catch
            {
            }
        }

        private void InitTrayIcon()
        {
            _trayMenu = new ContextMenuStrip();

            ToolStripMenuItem itemStop = new ToolStripMenuItem("Arresta Automazione");
            itemStop.Font = new Font(itemStop.Font, FontStyle.Bold);
            itemStop.Click += delegate(object s, EventArgs e)
            {
                TriggerPanicStop("TRAY_MENU_STOP");
            };

            ToolStripMenuItem itemToggle = new ToolStripMenuItem("Mostra/Nascondi Overlay");
            itemToggle.Click += delegate(object s, EventArgs e)
            {
                _manualPinVisible = !_manualPinVisible;
                MaybeReloadOverlayConfigFromDisk();
            SyncOverlayFromIpc();
            };

            ToolStripMenuItem itemButtonsMenu = new ToolStripMenuItem("Pulsanti STOP");
            _trayCornerItems = new ToolStripMenuItem[4];
            for (int i = 0; i < 4; i++)
            {
                int cornerIdx = i;
                ToolStripMenuItem cornerItem = new ToolStripMenuItem(CornerMenuLabels[i]);
                cornerItem.Click += delegate(object s, EventArgs e)
                {
                    ToggleCornerVisibility(cornerIdx);
                };
                _trayCornerItems[i] = cornerItem;
                itemButtonsMenu.DropDownItems.Add(cornerItem);
            }
            itemButtonsMenu.DropDownItems.Add(new ToolStripSeparator());
            ToolStripMenuItem itemResetPos = new ToolStripMenuItem("Ripristina posizioni predefinite");
            itemResetPos.Click += delegate(object s, EventArgs e)
            {
                ResetDefaultPositions();
            };
            itemButtonsMenu.DropDownItems.Add(itemResetPos);
            UpdateTrayCornerMenuState();

            ToolStripMenuItem itemKill = new ToolStripMenuItem("Kill Worker");
            itemKill.Click += delegate(object s, EventArgs e)
            {
                KillActiveWorker();
            };

            ToolStripMenuItem itemExit = new ToolStripMenuItem("Esci");
            itemExit.Click += delegate(object s, EventArgs e)
            {
                CleanExit();
            };

            _trayMenu.Items.Add(itemStop);
            _trayMenu.Items.Add(itemToggle);
            _trayMenu.Items.Add(itemButtonsMenu);
            _trayMenu.Items.Add(new ToolStripSeparator());
            _trayMenu.Items.Add(itemKill);
            _trayMenu.Items.Add(itemExit);

            _trayIcon = new NotifyIcon();
            _trayIcon.Icon = _iconIdle;
            _trayIcon.Text = "Computer-Use AI: Idle (Zero-Focus)";
            _trayIcon.ContextMenuStrip = _trayMenu;
            _trayIcon.Visible = false;
            _trayIcon.MouseClick += delegate(object sender, MouseEventArgs e)
            {
                if (e.Button == MouseButtons.Left)
                {
                    int curState = 0;
                    int curVisual = 0;
                    try
                    {
                        if (_view != null)
                        {
                            curState = _view.ReadInt32(MMF_OFFSET_STATE);
                            curVisual = _view.ReadInt32(MMF_OFFSET_VISUAL_LEVEL);
                        }
                    }
                    catch
                    {
                    }

                    if (curState == 1 || curVisual >= 1)
                    {
                        TriggerPanicStop("TRAY_LEFT_CLICK");
                    }
                    else if (curState == 2)
                    {
                        try
                        {
                            if (_view != null)
                            {
                                _view.Write(MMF_OFFSET_STATE, 0);
                                _view.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                            }
                        }
                        catch
                        {
                        }
                        _stoppedFeedbackUntilUtc = DateTime.MinValue;
                        _stoppedTrayResetAtUtc = DateTime.MinValue;
                        MaybeReloadOverlayConfigFromDisk();
            SyncOverlayFromIpc();
                    }
                }
            };
        }

        private void InstallGlobalKeyboardHook()
        {
            try
            {
                _hookDelegate = new OverlayNative.LowLevelKeyboardProc(KeyboardHookCallback);
                IntPtr hMod = OverlayNative.GetModuleHandle(null);
                _hookHandle = OverlayNative.SetWindowsHookEx(OverlayNative.WH_KEYBOARD_LL, _hookDelegate, hMod, 0);
            }
            catch
            {
            }
        }

        private IntPtr KeyboardHookCallback(int nCode, IntPtr wParam, IntPtr lParam)
        {
            try
            {
                if (nCode >= 0 && (wParam == (IntPtr)OverlayNative.WM_KEYDOWN || wParam == (IntPtr)OverlayNative.WM_SYSKEYDOWN))
                {
                    OverlayNative.KBDLLHOOKSTRUCT kb = (OverlayNative.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(
                        lParam,
                        typeof(OverlayNative.KBDLLHOOKSTRUCT));

                    bool injected = (kb.flags & OverlayNative.LLKHF_INJECTED) != 0 ||
                                    (kb.flags & OverlayNative.LLKHF_LOWER_IL_INJECTED) != 0;

                    if (!injected && (kb.vkCode == OverlayNative.VK_ESCAPE || kb.vkCode == OverlayNative.VK_PAUSE))
                    {
                        if (_view != null)
                        {
                            int state = _view.ReadInt32(MMF_OFFSET_STATE);
                            int suppressEsc = _view.ReadInt32(MMF_OFFSET_SUPPRESS_ESC);
                            if (state == 1 && suppressEsc == 0)
                            {
                                // Immediately set IPC stop flags synchronously inside LL hook,
                                // schedule UI update asynchronously, and consume the key event.
                                int nextStopSeq = _view.ReadInt32(MMF_OFFSET_STOP_SEQ) + 1;
                                _view.Write(MMF_OFFSET_STOP_SEQ, nextStopSeq);
                                _view.Write(MMF_OFFSET_STOP_REQUESTED, 1);
                                _view.Write(MMF_OFFSET_STATE, 2);
                                _view.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                                if (_stopEvent != null) _stopEvent.Set();
                                if (_stateEvent != null) _stateEvent.Set();

                                if (_lastState != 2)
                                {
                                    DateTime nowUtc = DateTime.UtcNow;
                                    _stoppedFeedbackUntilUtc = nowUtc.AddMilliseconds(STOPPED_FEEDBACK_MS);
                                    _stoppedTrayResetAtUtc = nowUtc.AddMilliseconds(STOPPED_TRAY_AUTORESET_MS);
                                }
                                if (this.IsHandleCreated && !this.IsDisposed && !_exiting)
                                {
                                    this.BeginInvoke(new MethodInvoker(SyncOverlayFromIpc));
                                }
                                return new IntPtr(1);
                            }
                        }
                    }
                }
            }
            catch
            {
            }
            return OverlayNative.CallNextHookEx(_hookHandle, nCode, wParam, lParam);
        }

        private void StartStateEventWaiter()
        {
            if (_stateEvent == null || _exitEvent == null) return;
            _stateWaitThread = new Thread(new ThreadStart(StateEventWaitLoop));
            _stateWaitThread.IsBackground = true;
            _stateWaitThread.Name = "StopOverlayStateEventWaiter";
            _stateWaitThread.Start();
        }

        private void StateEventWaitLoop()
        {
            WaitHandle[] handles = new WaitHandle[] { _exitEvent, _stateEvent };
            while (!_exiting)
            {
                try
                {
                    int idx = WaitHandle.WaitAny(handles, 250);
                    if (idx == 0 || _exiting)
                    {
                        break;
                    }
                    if (idx == 1 && this.IsHandleCreated && !this.IsDisposed && !_exiting)
                    {
                        this.BeginInvoke(new MethodInvoker(SyncOverlayFromIpc));
                    }
                }
                catch
                {
                    if (_exiting) break;
                    Thread.Sleep(50);
                }
            }
        }

        public void TriggerPanicStop(string source)
        {
            try
            {
                if (_view != null)
                {
                    int nextStopSeq = _view.ReadInt32(MMF_OFFSET_STOP_SEQ) + 1;
                    _view.Write(MMF_OFFSET_STOP_SEQ, nextStopSeq);
                    _view.Write(MMF_OFFSET_STOP_REQUESTED, 1); // StopRequested = 1
                    _view.Write(MMF_OFFSET_STATE, 2);          // State = 2 (Stopped)
                    _view.Write(MMF_OFFSET_VISUAL_LEVEL, 0);   // VisualLevel = 0
                }
                if (_stopEvent != null) _stopEvent.Set();
                if (_stateEvent != null) _stateEvent.Set();
            }
            catch
            {
            }

            DateTime nowUtc = DateTime.UtcNow;
            _stoppedFeedbackUntilUtc = nowUtc.AddMilliseconds(STOPPED_FEEDBACK_MS);
            _stoppedTrayResetAtUtc = nowUtc.AddMilliseconds(STOPPED_TRAY_AUTORESET_MS);
            MaybeReloadOverlayConfigFromDisk();
            SyncOverlayFromIpc();
        }

        private void KillActiveWorker()
        {
            TriggerPanicStop("TRAY_KILL_WORKER");
            try
            {
                int workerPid = _view != null ? _view.ReadInt32(MMF_OFFSET_WORKER_PID) : _monitoredWorkerPid;
                if (_view != null) _view.Write(MMF_OFFSET_KILL_WORKER, 1);
                if (workerPid > 0)
                {
                    using (Process p = Process.GetProcessById(workerPid))
                    {
                        p.Kill();
                    }
                }
            }
            catch
            {
            }
        }

        private void EnsureTrayIconPromoted()
        {
            try
            {
                using (RegistryKey root = Registry.CurrentUser.OpenSubKey(@"Control Panel\NotifyIconSettings", true))
                {
                    if (root == null) return;
                    bool foundAny = false;
                    string[] subNames = root.GetSubKeyNames();
                    for (int i = 0; i < subNames.Length; i++)
                    {
                        try
                        {
                            using (RegistryKey sub = root.OpenSubKey(subNames[i], true))
                            {
                                if (sub == null) continue;
                                string exePath = sub.GetValue("ExecutablePath") as string;
                                if (!string.IsNullOrEmpty(exePath) &&
                                    exePath.IndexOf("StopOverlay.exe", StringComparison.OrdinalIgnoreCase) >= 0)
                                {
                                    foundAny = true;
                                    object cur = sub.GetValue("IsPromoted");
                                    int curVal = 0;
                                    if (cur is int) curVal = (int)cur;
                                    if (curVal != 1)
                                    {
                                        sub.SetValue("IsPromoted", 1, RegistryValueKind.DWord);
                                    }
                                }
                            }
                        }
                        catch
                        {
                        }
                    }
                    if (foundAny)
                    {
                        _trayPromotedOnce = true;
                    }
                }
            }
            catch
            {
            }
        }

        private void UpdateTrayVisualState(int state, int visualLevel)
        {
            bool shouldShowTray = (state == 1 || visualLevel >= 1 || state == 2 || _manualPinVisible);
            if (state == _lastState && visualLevel == _lastVisualLevel)
            {
                if (_trayIcon != null && _trayIcon.Visible != shouldShowTray)
                {
                    _trayIcon.Visible = shouldShowTray;
                }
                if (shouldShowTray && !_trayPromotedOnce)
                {
                    EnsureTrayIconPromoted();
                }
                return;
            }
            _lastState = state;
            _lastVisualLevel = visualLevel;

            if (_trayIcon == null) return;

            if (state == 2)
            {
                _trayIcon.Icon = _iconStopped;
                _trayIcon.Text = "Computer-Use AI: Automazione Arrestata";
            }
            else if (visualLevel >= 2)
            {
                _trayIcon.Icon = _iconActive;
                _trayIcon.Text = "Computer-Use AI: Controllo PC Temporaneo (ESC per arrestare)";
            }
            else if (state == 1 || visualLevel == 1)
            {
                _trayIcon.Icon = _iconActive;
                _trayIcon.Text = "Computer-Use AI: In esecuzione (Click o ESC per arrestare)";
            }
            else
            {
                _trayIcon.Icon = _iconIdle;
                _trayIcon.Text = "Computer-Use AI: Idle (Zero-Focus)";
            }

            if (_trayIcon.Visible != shouldShowTray)
            {
                _trayIcon.Visible = shouldShowTray;
            }
            if (shouldShowTray && !_trayPromotedOnce)
            {
                EnsureTrayIconPromoted();
            }
        }

        private void MaybeReloadOverlayConfigFromDisk()
        {
            DateTime nowUtc = DateTime.UtcNow;
            if ((nowUtc - _lastConfigCheckUtc).TotalMilliseconds < 1000.0) return;
            _lastConfigCheckUtc = nowUtc;

            try
            {
                string cfgPath = ResolveConfigFilePath();
                if (string.IsNullOrEmpty(cfgPath)) return;
                bool exists = File.Exists(cfgPath);
                bool changed = false;
                if (exists)
                {
                    DateTime wt = File.GetLastWriteTimeUtc(cfgPath);
                    if (wt > _lastConfigFileWriteUtc)
                    {
                        changed = true;
                    }
                }
                else if (_lastConfigFileWriteUtc != DateTime.MinValue)
                {
                    _lastConfigFileWriteUtc = DateTime.MinValue;
                    changed = true;
                }

                if (!changed) return;

                LoadOverlayConfig();
                UpdateCornersCanClose();
                UpdateTrayCornerMenuState();

                if (_cornersVisible && _cornerForms != null && _cornerConfigs != null)
                {
                    for (int i = 0; i < 4; i++)
                    {
                        if (_cornerConfigs[i].Visible)
                        {
                            if (!_cornerForms[i].IsDragging)
                            {
                                _cornerForms[i].ShowAtBounds(new Rectangle(_cornerConfigs[i].X, _cornerConfigs[i].Y, CORNER_WIDTH, CORNER_HEIGHT));
                            }
                        }
                        else
                        {
                            _cornerForms[i].HideOverlay();
                        }
                    }
                    WriteCurrentOverlayRects();
                }
            }
            catch
            {
            }
        }

        private void OnPollTimerTick(object sender, EventArgs e)
        {
            if (_exiting) return;

            if (_selfTestMode)
            {
                SaveOverlayPosition();
                CleanExit();
                return;
            }

            if (_monitoredWorkerPid > 0)
            {
                try
                {
                    using (Process p = Process.GetProcessById(_monitoredWorkerPid))
                    {
                        if (p.HasExited)
                        {
                            CleanExit();
                            return;
                        }
                    }
                }
                catch
                {
                    CleanExit();
                    return;
                }
            }

            MaybeReloadOverlayConfigFromDisk();
            SyncOverlayFromIpc();
        }

        private string ReadActiveAppLabelFromMmf()
        {
            if (_view == null) return DEFAULT_APP_LABEL;
            try
            {
                int len = _view.ReadInt32(MMF_OFFSET_APP_LABEL_LEN);
                if (len <= 0) return DEFAULT_APP_LABEL;
                if (len > MMF_APP_LABEL_MAX_BYTES) len = MMF_APP_LABEL_MAX_BYTES;
                byte[] buf = new byte[len];
                _view.ReadArray<byte>(MMF_OFFSET_APP_LABEL_BYTES, buf, 0, len);
                string decoded = Encoding.UTF8.GetString(buf).Trim('\0', ' ', '\t', '\r', '\n');
                return string.IsNullOrEmpty(decoded) ? DEFAULT_APP_LABEL : decoded;
            }
            catch
            {
                return DEFAULT_APP_LABEL;
            }
        }

        private void UpdateCornersAppLabel(string label)
        {
            string effective = string.IsNullOrWhiteSpace(label) ? DEFAULT_APP_LABEL : label.Trim();
            if (string.Equals(effective, _lastAppLabel, StringComparison.Ordinal)) return;
            _lastAppLabel = effective;
            if (_cornerForms == null) return;
            for (int i = 0; i < _cornerForms.Length; i++)
            {
                if (_cornerForms[i] != null)
                {
                    _cornerForms[i].SetAppLabel(effective);
                }
            }
        }

        private void HideAllGhostCursors()
        {
            if (_ghostCursor != null)
            {
                try { _ghostCursor.HideCursor(); } catch { }
            }
        }

        private void SyncOverlayFromIpc()
        {
            if (_exiting) return;

            int state = 0;
            int visualLevel = 0;
            long ticks = 0;
            string appLabel = DEFAULT_APP_LABEL;

            try
            {
                if (_view != null)
                {
                    state = _view.ReadInt32(MMF_OFFSET_STATE);
                    ticks = _view.ReadInt64(MMF_OFFSET_LAST_ACTIVE_TICKS);
                    visualLevel = _view.ReadInt32(MMF_OFFSET_VISUAL_LEVEL);
                    appLabel = ReadActiveAppLabelFromMmf();
                    if (ticks > 0)
                    {
                        _lastActiveUtc = new DateTime(ticks, DateTimeKind.Utc);
                    }
                }
            }
            catch
            {
            }

            UpdateCornersAppLabel(appLabel);

            if (state == 3)
            {
                ShowCentralOverlay(false);
                HideAllGhostCursors();
                HideCorners();
                CleanExit();
                return;
            }

            // State 2: Stopped (brief 1.5s dark-red feedback, then auto-reset tray to Idle after 4s)
            if (state == 2)
            {
                HideAllGhostCursors();
                DateTime nowUtc = DateTime.UtcNow;
                if (_lastState != 2)
                {
                    _stoppedFeedbackUntilUtc = nowUtc.AddMilliseconds(STOPPED_FEEDBACK_MS);
                    _stoppedTrayResetAtUtc = nowUtc.AddMilliseconds(STOPPED_TRAY_AUTORESET_MS);
                }
                ShowCentralOverlay(false);
                if (_stoppedTrayResetAtUtc > DateTime.MinValue && nowUtc >= _stoppedTrayResetAtUtc)
                {
                    try
                    {
                        if (_view != null)
                        {
                            _view.Write(MMF_OFFSET_STATE, 0);
                            _view.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                        }
                    }
                    catch
                    {
                    }
                    _stoppedFeedbackUntilUtc = DateTime.MinValue;
                    _stoppedTrayResetAtUtc = DateTime.MinValue;
                    if (_manualPinVisible)
                    {
                        ShowCorners(false);
                    }
                    else
                    {
                        HideCorners();
                    }
                    UpdateTrayVisualState(0, 0);
                    return;
                }
                if (nowUtc < _stoppedFeedbackUntilUtc)
                {
                    ShowCorners(true);
                }
                else if (_manualPinVisible)
                {
                    ShowCorners(false);
                }
                else
                {
                    HideCorners();
                }
                UpdateTrayVisualState(2, 0);
                return;
            }

            _stoppedFeedbackUntilUtc = DateTime.MinValue;
            _stoppedTrayResetAtUtc = DateTime.MinValue;

            // State 2 VisualLevel: Physical / Foreground control (4 corners + semi-transparent click-through central overlay)
            if (visualLevel >= 2)
            {
                HideAllGhostCursors();
                ShowCorners(false);
                ShowCentralOverlay(true);
                UpdateTrayVisualState(1, visualLevel);
                return;
            }

            // VisualLevel < 2 -> hide central overlay immediately
            ShowCentralOverlay(false);

            // Poll Ghost Cursor in State 1 / background (only shown when target window pixel is visible)
            if (_ghostCursorEnabled && !_selfTestMode && _view != null && (state == 1 || visualLevel == 1))
            {
                try
                {
                    int gSeq = _view.ReadInt32(MMF_OFFSET_GHOST_SEQ);
                    if (gSeq != 0 && gSeq != _lastGhostSeq)
                    {
                        _lastGhostSeq = gSeq;
                        long gTicks = _view.ReadInt64(MMF_OFFSET_GHOST_TICKS);
                        if (gTicks > 0 && (DateTime.UtcNow - new DateTime(gTicks, DateTimeKind.Utc)).TotalMilliseconds < 1500.0)
                        {
                            int gx = _view.ReadInt32(MMF_OFFSET_GHOST_X);
                            int gy = _view.ReadInt32(MMF_OFFSET_GHOST_Y);
                            int gKind = _view.ReadInt32(MMF_OFFSET_GHOST_KIND);
                            long gHwndRaw = _view.ReadInt64(MMF_OFFSET_GHOST_HWND);
                            if (gHwndRaw != 0L)
                            {
                                if (_ghostCursor == null || _ghostCursor.IsDisposed)
                                {
                                    _ghostCursor = new GhostCursorForm();
                                }
                                _ghostCursor.MoveToAndClick(gx, gy, gKind, new IntPtr(gHwndRaw));
                            }
                        }
                    }
                }
                catch
                {
                }
            }

            // State 1 VisualLevel: Background UIA / PostMessage persistence with 7s inactivity auto-hide
            if (state == 1 || visualLevel == 1)
            {
                DateTime refUtc = ticks > 0 ? new DateTime(ticks, DateTimeKind.Utc) : _lastActiveUtc;
                double idleMs = refUtc > DateTime.MinValue ? (DateTime.UtcNow - refUtc).TotalMilliseconds : 0.0;

                if (idleMs > INACTIVITY_AUTOHIDE_MS && !_manualPinVisible)
                {
                    HideCorners();
                    try
                    {
                        if (_view != null)
                        {
                            long latestTicks = _view.ReadInt64(MMF_OFFSET_LAST_ACTIVE_TICKS);
                            int latestLevel = _view.ReadInt32(MMF_OFFSET_VISUAL_LEVEL);
                            if (latestTicks == ticks && latestLevel < 2)
                            {
                                _view.Write(MMF_OFFSET_STATE, 0);
                                _view.Write(MMF_OFFSET_VISUAL_LEVEL, 0);
                            }
                        }
                    }
                    catch
                    {
                    }
                    UpdateTrayVisualState(0, 0);
                }
                else
                {
                    ShowCorners(false);
                    UpdateTrayVisualState(1, 1);
                }
                return;
            }

            // State 0: Read-Only / Hidden
            if (_manualPinVisible)
            {
                ShowCorners(false);
            }
            else
            {
                HideCorners();
            }
            UpdateTrayVisualState(0, 0);
        }

        private void CleanExit()
        {
            if (_exiting) return;
            _exiting = true;

            try
            {
                if (_exitEvent != null)
                {
                    _exitEvent.Set();
                }
            }
            catch
            {
            }

            try
            {
                if (_pollTimer != null)
                {
                    _pollTimer.Stop();
                    _pollTimer.Dispose();
                    _pollTimer = null;
                }
            }
            catch
            {
            }

            try
            {
                ShowCentralOverlay(false);
                HideCorners();
                ClearOverlayRects();
            }
            catch
            {
            }

            try
            {
                if (_hookHandle != IntPtr.Zero)
                {
                    OverlayNative.UnhookWindowsHookEx(_hookHandle);
                    _hookHandle = IntPtr.Zero;
                }
            }
            catch
            {
            }

            try
            {
                if (_trayIcon != null)
                {
                    _trayIcon.Visible = false;
                    _trayIcon.Dispose();
                    _trayIcon = null;
                }
            }
            catch
            {
            }

            try
            {
                if (_cornerForms != null)
                {
                    for (int i = 0; i < _cornerForms.Length; i++)
                    {
                        if (_cornerForms[i] != null)
                        {
                            _cornerForms[i].Dispose();
                            _cornerForms[i] = null;
                        }
                    }
                }
                if (_centralForm != null)
                {
                    _centralForm.Dispose();
                    _centralForm = null;
                }
                if (_ghostCursor != null)
                {
                    _ghostCursor.Dispose();
                    _ghostCursor = null;
                }
            }
            catch
            {
            }

            try { if (_view != null) { _view.Dispose(); _view = null; } } catch { }
            try { if (_mmf != null) { _mmf.Dispose(); _mmf = null; } } catch { }
            try { if (_rectsView != null) { _rectsView.Dispose(); _rectsView = null; } } catch { }
            try { if (_rectsMmf != null) { _rectsMmf.Dispose(); _rectsMmf = null; } } catch { }
            try { if (_stopEvent != null) { _stopEvent.Dispose(); _stopEvent = null; } } catch { }
            try { if (_stateEvent != null) { _stateEvent.Dispose(); _stateEvent = null; } } catch { }
            try { if (_exitEvent != null) { _exitEvent.Dispose(); _exitEvent = null; } } catch { }

            Application.Exit();
        }

        protected override void SetVisibleCore(bool value)
        {
            if (!this.IsHandleCreated)
            {
                CreateHandle();
            }
            base.SetVisibleCore(false);
        }
    }

    internal sealed class ConfirmActionForm : Form
    {
        private readonly DateTime _deadlineUtc;
        private readonly System.Windows.Forms.Timer _countdownTimer;
        private readonly Label _lblCountdown;
        private readonly Button _btnDeny;
        private int _resultExitCode = 1; // Fail-closed default
        private int _lastDisplayedSec = -1;

        public int ResultExitCode
        {
            get { return _resultExitCode; }
        }

        public ConfirmActionForm(string appName, string actionName, string detailText, int timeoutSec)
        {
            int clampedSec = timeoutSec;
            if (clampedSec < 5) clampedSec = 5;
            if (clampedSec > 300) clampedSec = 300;
            _deadlineUtc = DateTime.UtcNow.AddSeconds(clampedSec);

            string safeApp = string.IsNullOrEmpty(appName) ? "(sconosciuta)" : appName;
            string safeAction = string.IsNullOrEmpty(actionName) ? "(azione)" : actionName;
            string safeDetail = string.IsNullOrEmpty(detailText) ? "(nessun dettaglio)" : detailText;

            this.Text = "Computer-Use AI \u2014 Conferma Azione Sensibile";
            this.FormBorderStyle = FormBorderStyle.FixedDialog;
            this.StartPosition = FormStartPosition.CenterScreen;
            this.MaximizeBox = false;
            this.MinimizeBox = false;
            this.TopMost = true;
            this.ShowInTaskbar = true;
            this.AutoScaleMode = AutoScaleMode.Font;
            this.Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);
            this.BackColor = Color.White;
            this.ClientSize = new Size(540, 300);

            TableLayoutPanel root = new TableLayoutPanel();
            root.Dock = DockStyle.Fill;
            root.ColumnCount = 1;
            root.RowCount = 4;
            root.Padding = new Padding(0);
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 52f));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 30f));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 58f));

            // Header banner
            Panel headerPanel = new Panel();
            headerPanel.Dock = DockStyle.Fill;
            headerPanel.BackColor = Color.FromArgb(185, 28, 28);
            headerPanel.Padding = new Padding(16, 0, 16, 0);

            Label lblHeader = new Label();
            lblHeader.Dock = DockStyle.Fill;
            lblHeader.Text = "\u26A0 Conferma richiesta \u2014 Azione sensibile (Tier 2)";
            lblHeader.ForeColor = Color.White;
            lblHeader.Font = new Font("Segoe UI", 11f, FontStyle.Bold);
            lblHeader.TextAlign = ContentAlignment.MiddleLeft;
            headerPanel.Controls.Add(lblHeader);

            // Body info grid
            TableLayoutPanel infoGrid = new TableLayoutPanel();
            infoGrid.Dock = DockStyle.Fill;
            infoGrid.ColumnCount = 2;
            infoGrid.RowCount = 3;
            infoGrid.Padding = new Padding(16, 12, 16, 6);
            infoGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 96f));
            infoGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
            infoGrid.RowStyles.Add(new RowStyle(SizeType.Absolute, 28f));
            infoGrid.RowStyles.Add(new RowStyle(SizeType.Absolute, 28f));
            infoGrid.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));

            Label lblAppKey = CreateKeyLabel("App:");
            Label lblAppVal = CreateValueLabel(safeApp, true);
            Label lblActKey = CreateKeyLabel("Azione:");
            Label lblActVal = CreateValueLabel(safeAction, false);
            Label lblDetKey = CreateKeyLabel("Dettaglio:");

            TextBox txtDetail = new TextBox();
            txtDetail.Dock = DockStyle.Fill;
            txtDetail.Multiline = true;
            txtDetail.ReadOnly = true;
            txtDetail.TabStop = false;
            txtDetail.BorderStyle = BorderStyle.FixedSingle;
            txtDetail.BackColor = Color.FromArgb(248, 250, 252);
            txtDetail.ForeColor = Color.FromArgb(30, 41, 59);
            txtDetail.ScrollBars = ScrollBars.Vertical;
            txtDetail.Text = safeDetail;

            infoGrid.Controls.Add(lblAppKey, 0, 0);
            infoGrid.Controls.Add(lblAppVal, 1, 0);
            infoGrid.Controls.Add(lblActKey, 0, 1);
            infoGrid.Controls.Add(lblActVal, 1, 1);
            infoGrid.Controls.Add(lblDetKey, 0, 2);
            infoGrid.Controls.Add(txtDetail, 1, 2);

            // Countdown row
            _lblCountdown = new Label();
            _lblCountdown.Dock = DockStyle.Fill;
            _lblCountdown.Padding = new Padding(16, 0, 16, 0);
            _lblCountdown.TextAlign = ContentAlignment.MiddleLeft;
            _lblCountdown.ForeColor = Color.FromArgb(185, 28, 28);
            _lblCountdown.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);

            // Buttons bar
            FlowLayoutPanel btnPanel = new FlowLayoutPanel();
            btnPanel.Dock = DockStyle.Fill;
            btnPanel.FlowDirection = FlowDirection.RightToLeft;
            btnPanel.Padding = new Padding(12, 10, 14, 10);
            btnPanel.BackColor = Color.FromArgb(244, 244, 245);
            btnPanel.WrapContents = false;

            _btnDeny = CreateActionButton("Blocca", Color.FromArgb(220, 38, 38), 104);
            _btnDeny.Click += delegate(object s, EventArgs e)
            {
                _resultExitCode = 1;
                this.Close();
            };

            Button btnApproveSession = CreateActionButton("Approva app (sessione)", Color.FromArgb(29, 78, 216), 190);
            btnApproveSession.Click += delegate(object s, EventArgs e)
            {
                _resultExitCode = 10;
                this.Close();
            };

            Button btnApproveOnce = CreateActionButton("Approva (1 volta)", Color.FromArgb(21, 128, 61), 156);
            btnApproveOnce.Click += delegate(object s, EventArgs e)
            {
                _resultExitCode = 0;
                this.Close();
            };

            btnPanel.Controls.Add(_btnDeny);
            btnPanel.Controls.Add(btnApproveSession);
            btnPanel.Controls.Add(btnApproveOnce);

            root.Controls.Add(headerPanel, 0, 0);
            root.Controls.Add(infoGrid, 0, 1);
            root.Controls.Add(_lblCountdown, 0, 2);
            root.Controls.Add(btnPanel, 0, 3);
            this.Controls.Add(root);

            // Safety: ESC closes as Blocca; Enter does NOT accidentally approve
            this.CancelButton = _btnDeny;
            this.AcceptButton = null;

            _countdownTimer = new System.Windows.Forms.Timer();
            _countdownTimer.Interval = 250;
            _countdownTimer.Tick += OnCountdownTick;

            this.Shown += delegate(object s, EventArgs e)
            {
                UpdateCountdownText();
                _countdownTimer.Start();
                try
                {
                    this.TopMost = true;
                    this.Activate();
                    this.BringToFront();
                    _btnDeny.Focus();
                }
                catch
                {
                }
            };
        }

        private static Label CreateKeyLabel(string text)
        {
            Label lbl = new Label();
            lbl.Dock = DockStyle.Fill;
            lbl.Text = text;
            lbl.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            lbl.ForeColor = Color.FromArgb(71, 85, 105);
            lbl.TextAlign = ContentAlignment.MiddleLeft;
            return lbl;
        }

        private static Label CreateValueLabel(string text, bool bold)
        {
            Label lbl = new Label();
            lbl.Dock = DockStyle.Fill;
            lbl.Text = text;
            lbl.Font = new Font("Segoe UI", 9.5f, bold ? FontStyle.Bold : FontStyle.Regular);
            lbl.ForeColor = Color.FromArgb(15, 23, 42);
            lbl.TextAlign = ContentAlignment.MiddleLeft;
            lbl.AutoEllipsis = true;
            return lbl;
        }

        private static Button CreateActionButton(string text, Color backColor, int width)
        {
            Button btn = new Button();
            btn.Text = text;
            btn.Width = width;
            btn.Height = 34;
            btn.Margin = new Padding(8, 0, 0, 0);
            btn.FlatStyle = FlatStyle.Flat;
            btn.FlatAppearance.BorderSize = 0;
            btn.BackColor = backColor;
            btn.ForeColor = Color.White;
            btn.Font = new Font("Segoe UI", 9.25f, FontStyle.Bold);
            btn.Cursor = Cursors.Hand;
            return btn;
        }

        private void OnCountdownTick(object sender, EventArgs e)
        {
            // Also honor external Panic/Stop event (e.g. physical ESC consumed by StopOverlay daemon)
            try
            {
                EventWaitHandle stopEvt;
                if (EventWaitHandle.TryOpenExisting(StopOverlayForm.SHARED_STOP_EVENT_NAME, out stopEvt))
                {
                    using (stopEvt)
                    {
                        if (stopEvt.WaitOne(0))
                        {
                            _resultExitCode = 1;
                            _countdownTimer.Stop();
                            this.Close();
                            return;
                        }
                    }
                }
            }
            catch
            {
            }

            if (DateTime.UtcNow >= _deadlineUtc)
            {
                _resultExitCode = 1;
                _countdownTimer.Stop();
                this.Close();
                return;
            }

            UpdateCountdownText();
        }

        private void UpdateCountdownText()
        {
            double rem = (_deadlineUtc - DateTime.UtcNow).TotalSeconds;
            int sec = (int)Math.Ceiling(rem);
            if (sec < 0) sec = 0;
            if (sec != _lastDisplayedSec)
            {
                _lastDisplayedSec = sec;
                _lblCountdown.Text = string.Format(
                    CultureInfo.InvariantCulture,
                    "Blocco automatico tra {0}s (ESC o chiudi per bloccare).",
                    sec);
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && _countdownTimer != null)
            {
                _countdownTimer.Stop();
                _countdownTimer.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            OverlayNative.EnableDpiAwareness();

            int workerPid = 0;
            bool selfTest = false;
            bool confirmMode = false;
            string confirmApp = "";
            string confirmAction = "";
            string confirmDetail = "";
            int confirmTimeout = 45;

            if (args != null)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    string a = (args[i] ?? "").Trim();
                    if (string.Equals(a, "--confirm", StringComparison.OrdinalIgnoreCase))
                    {
                        confirmMode = true;
                    }
                    else if (string.Equals(a, "--app", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        confirmApp = args[i + 1] ?? "";
                        i++;
                    }
                    else if (string.Equals(a, "--action", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        confirmAction = args[i + 1] ?? "";
                        i++;
                    }
                    else if (string.Equals(a, "--detail", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        confirmDetail = args[i + 1] ?? "";
                        i++;
                    }
                    else if (string.Equals(a, "--timeout", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        int parsedTimeout;
                        if (int.TryParse(args[i + 1], NumberStyles.Integer, CultureInfo.InvariantCulture, out parsedTimeout))
                        {
                            confirmTimeout = parsedTimeout;
                        }
                        i++;
                    }
                    else if (string.Equals(a, "--self-test", StringComparison.OrdinalIgnoreCase) ||
                             string.Equals(a, "--init-config", StringComparison.OrdinalIgnoreCase))
                    {
                        selfTest = true;
                    }
                    else if (string.Equals(a, "--worker-pid", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        int.TryParse(args[i + 1], NumberStyles.Integer, CultureInfo.InvariantCulture, out workerPid);
                        i++;
                    }
                }
            }

            if (confirmMode)
            {
                int exitCode = 1;
                try
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (ConfirmActionForm confirmForm = new ConfirmActionForm(confirmApp, confirmAction, confirmDetail, confirmTimeout))
                    {
                        confirmForm.ShowDialog();
                        exitCode = confirmForm.ResultExitCode;
                    }
                }
                catch
                {
                    exitCode = 1;
                }
                Environment.Exit(exitCode);
                return;
            }

            bool createdNew = false;
            using (Mutex singleMutex = new Mutex(true, "Local\\AntigravityStopOverlayMutex", out createdNew))
            {
                if (!createdNew && !selfTest)
                {
                    return;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                StopOverlayForm form = new StopOverlayForm(workerPid, selfTest);
                Application.Run(form);
            }
        }
    }
}
