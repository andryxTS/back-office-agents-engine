// ============================================================================
// Module 3/9: Interop/NativeMethods.cs
// Win32, GDI, Shcore, DWM, COM & Low-Level Keyboard Hook P/Invoke Declarations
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
    // ========================================================================
    // Win32, GDI, Shcore, DWM & COM P/Invoke Declarations
    // ========================================================================
    internal static class NativeMethods
    {
        public const uint CLSCTX_INPROC_SERVER = 0x1;
        public const uint COINIT_MULTITHREADED = 0x0;

        public static readonly IntPtr DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = new IntPtr(-4);
        public const int PROCESS_PER_MONITOR_DPI_AWARE = 2;
        public const int MDT_EFFECTIVE_DPI = 0;
        public const uint MONITOR_DEFAULTTONEAREST = 2;

        public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
        public const uint DESKTOP_ALL_ACCESS = 0x01FF;
        public const int UOI_NAME = 2;

        public const int DWMWA_CLOAKED = 14;
        public const uint PW_RENDERFULLCONTENT = 0x00000002;

        public const uint SRCCOPY = 0x00CC0020;
        public const uint CAPTUREBLT = 0x40000000;
        public const uint RASTER_OP = SRCCOPY | CAPTUREBLT;
        public const int SM_CXSCREEN = 0;
        public const int SM_CYSCREEN = 1;
        public const int SM_XVIRTUALSCREEN = 76;
        public const int SM_YVIRTUALSCREEN = 77;
        public const int SM_CXVIRTUALSCREEN = 78;
        public const int SM_CYVIRTUALSCREEN = 79;

        public const int SW_SHOWNORMAL = 1;
        public const int SW_MAXIMIZE = 3;
        public const int SW_SHOWNOACTIVATE = 4;
        public const int SW_MINIMIZE = 6;
        public const int SW_SHOWMINNOACTIVE = 7;
        public const int SW_RESTORE = 9;
        public const int STARTF_USESHOWWINDOW = 0x00000001;
        public const uint CREATE_NEW_CONSOLE = 0x00000010;
        public const uint DESKTOP_READOBJECTS = 0x0001;
        public const uint GA_ROOT = 2;
        public const uint GW_HWNDPREV = 3;
        public static readonly IntPtr HWND_TOP = new IntPtr(0);
        public static readonly IntPtr HWND_BOTTOM = new IntPtr(1);
        public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
        public static readonly IntPtr HWND_NOTOPMOST = new IntPtr(-2);
        public const uint SWP_NOSIZE = 0x0001;
        public const uint SWP_NOMOVE = 0x0002;
        public const uint SWP_NOZORDER = 0x0004;
        public const uint SWP_NOACTIVATE = 0x0010;
        public const uint SWP_FRAMECHANGED = 0x0020;
        public const uint SWP_ASYNCWINDOWPOS = 0x4000;
        public const uint ASFW_ANY = unchecked((uint)-1);
        public const uint SEE_MASK_NOCLOSEPROCESS = 0x00000040;
        public const uint SEE_MASK_FLAG_NO_UI = 0x00000400;

        public const uint WM_SETTEXT = 0x000C;
        public const uint WM_GETTEXT = 0x000D;
        public const uint WM_GETTEXTLENGTH = 0x000E;
        public const uint WM_CLOSE = 0x0010;
        public const uint WM_KEYDOWN = 0x0100;
        public const uint WM_KEYUP = 0x0101;
        public const uint WM_CHAR = 0x0102;
        public const uint WM_COMMAND = 0x0111;
        public const uint WM_MOUSEMOVE = 0x0200;
        public const uint WM_LBUTTONDOWN = 0x0201;
        public const uint WM_LBUTTONUP = 0x0202;
        public const uint WM_LBUTTONDBLCLK = 0x0203;
        public const uint WM_RBUTTONDOWN = 0x0204;
        public const uint WM_RBUTTONUP = 0x0205;
        public const uint WM_MBUTTONDOWN = 0x0207;
        public const uint WM_MBUTTONUP = 0x0208;
        public const uint WM_MOUSEHWHEEL = 0x020E;
        public const int MK_LBUTTON = 0x0001;
        public const int MK_RBUTTON = 0x0002;
        public const int MK_SHIFT = 0x0004;
        public const int MK_CONTROL = 0x0008;
        public const int MK_MBUTTON = 0x0010;
        public const uint BM_CLICK = 0x00F5;
        public const uint EM_SETSEL = 0x00B1;
        public const uint EM_REPLACESEL = 0x00C2;

        public const uint CWP_SKIPINVISIBLE = 0x0001;
        public const uint CWP_SKIPDISABLED = 0x0002;
        public const uint CWP_SKIPTRANSPARENT = 0x0004;

        public const int GWL_STYLE = -16;
        public const int GWL_EXSTYLE = -20;
        public const int WS_CAPTION = 0x00C00000;
        public const int WS_THICKFRAME = 0x00040000;
        public const int WS_SYSMENU = 0x00080000;
        public const int WS_POPUP = unchecked((int)0x80000000);
        public const int WS_EX_TOPMOST = 0x00000008;
        public const int WS_EX_TOOLWINDOW = 0x00000080;

        public const uint SMTO_ABORTIFHUNG = 0x0002;

        public const int INPUT_MOUSE = 0;
        public const int INPUT_KEYBOARD = 1;
        public const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
        public const uint MOUSEEVENTF_LEFTUP = 0x0004;
        public const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
        public const uint MOUSEEVENTF_RIGHTUP = 0x0010;
        public const uint MOUSEEVENTF_MIDDLEDOWN = 0x0020;
        public const uint MOUSEEVENTF_MIDDLEUP = 0x0040;
        public const uint MOUSEEVENTF_HWHEEL = 0x1000;
        public const uint MOUSEEVENTF_VIRTUALDESK = 0x4000;
        public const uint MOUSEEVENTF_ABSOLUTE = 0x8000;
        public const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
        public const uint KEYEVENTF_KEYUP = 0x0002;
        public const uint KEYEVENTF_UNICODE = 0x0004;
        public const uint MAPVK_VK_TO_VSC = 0;
        public const ushort VK_RETURN = 0x0D;
        public const ushort VK_SHIFT = 0x10;
        public const ushort VK_CONTROL = 0x11;
        public const ushort VK_MENU = 0x12;
        public const ushort VK_CAPITAL = 0x14;
        public const ushort VK_SPACE = 0x20;
        public const ushort VK_PRIOR = 0x21;
        public const ushort VK_NEXT = 0x22;
        public const ushort VK_END = 0x23;
        public const ushort VK_HOME = 0x24;
        public const ushort VK_LEFT = 0x25;
        public const ushort VK_UP = 0x26;
        public const ushort VK_RIGHT = 0x27;
        public const ushort VK_DOWN = 0x28;
        public const ushort VK_SNAPSHOT = 0x2C;
        public const ushort VK_INSERT = 0x2D;
        public const ushort VK_LWIN = 0x5B;
        public const ushort VK_RWIN = 0x5C;
        public const ushort VK_APPS = 0x5D;
        public const ushort VK_F1 = 0x70;
        public const ushort VK_F2 = 0x71;
        public const ushort VK_F3 = 0x72;
        public const ushort VK_F4 = 0x73;
        public const ushort VK_F5 = 0x74;
        public const ushort VK_F6 = 0x75;
        public const ushort VK_F7 = 0x76;
        public const ushort VK_F8 = 0x77;
        public const ushort VK_F9 = 0x78;
        public const ushort VK_F10 = 0x79;
        public const ushort VK_F11 = 0x7A;
        public const ushort VK_F12 = 0x7B;
        public const ushort VK_F24 = 0x87;
        public const ushort VK_LSHIFT = 0xA0;
        public const ushort VK_RSHIFT = 0xA1;
        public const ushort VK_LCONTROL = 0xA2;
        public const ushort VK_RCONTROL = 0xA3;
        public const ushort VK_LMENU = 0xA4;
        public const ushort VK_RMENU = 0xA5;

        [StructLayout(LayoutKind.Sequential)]
        public struct RECT
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct POINT
        {
            public int X;
            public int Y;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct LASTINPUTINFO
        {
            public uint cbSize;
            public uint dwTime;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct MONITORINFOEXW
        {
            public int cbSize;
            public RECT rcMonitor;
            public RECT rcWork;
            public uint dwFlags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
            public string szDevice;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct BITMAPINFOHEADER
        {
            public uint biSize;
            public int biWidth;
            public int biHeight;
            public ushort biPlanes;
            public ushort biBitCount;
            public uint biCompression;
            public uint biSizeImage;
            public int biXPelsPerMeter;
            public int biYPelsPerMeter;
            public uint biClrUsed;
            public uint biClrImportant;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct BITMAPINFO
        {
            public BITMAPINFOHEADER bmiHeader;
            public uint bmiColors;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct INPUT
        {
            public int type;
            public InputUnion U;
        }

        [StructLayout(LayoutKind.Explicit)]
        public struct InputUnion
        {
            [FieldOffset(0)]
            public MOUSEINPUT mi;
            [FieldOffset(0)]
            public KEYBDINPUT ki;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct MOUSEINPUT
        {
            public int dx;
            public int dy;
            public uint mouseData;
            public uint dwFlags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct KEYBDINPUT
        {
            public ushort wVk;
            public ushort wScan;
            public uint dwFlags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
        public delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdcMonitor, IntPtr lprcMonitor, IntPtr dwData);

        [DllImport("ole32.dll")]
        public static extern int CoInitializeEx(IntPtr pvReserved, uint dwCoInit);

        [DllImport("ole32.dll")]
        public static extern int CoCreateInstance(
            ref Guid rclsid,
            IntPtr pUnkOuter,
            uint dwClsContext,
            ref Guid riid,
            out IntPtr ppv);

        [DllImport("oleaut32.dll")]
        public static extern void SysFreeString(IntPtr bstr);

        [DllImport("kernel32.dll")]
        public static extern uint GetCurrentThreadId();

        [DllImport("kernel32.dll")]
        public static extern uint GetTickCount();

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool QueryFullProcessImageNameW(
            IntPtr hProcess,
            uint dwFlags,
            StringBuilder lpExeName,
            ref uint lpdwSize);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern uint GetDpiForSystem();

        [DllImport("shcore.dll")]
        public static extern int SetProcessDpiAwareness(int awareness);

        [DllImport("shcore.dll")]
        public static extern int GetDpiForMonitor(IntPtr hmonitor, int dpiType, out uint dpiX, out uint dpiY);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr OpenDesktopW(string lpszDesktop, uint dwFlags, bool fInherit, uint dwDesiredAccess);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr OpenInputDesktop(uint dwFlags, bool fInherit, uint dwDesiredAccess);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetThreadDesktop(IntPtr hDesktop);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr GetThreadDesktop(uint dwThreadId);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool CloseDesktop(IntPtr hDesktop);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool GetUserObjectInformationW(
            IntPtr hObj,
            int nIndex,
            StringBuilder pvInfo,
            uint nLength,
            out uint lpnLengthNeeded);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool EnumDesktopWindows(IntPtr hDesktop, EnumWindowsProc lpfn, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprcClip, MonitorEnumProc lpfnEnum, IntPtr dwData);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool GetMonitorInfoW(IntPtr hMonitor, ref MONITORINFOEXW lpmi);

        [DllImport("user32.dll")]
        public static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint dwFlags);

        [DllImport("user32.dll")]
        public static extern int GetSystemMetrics(int nIndex);

        [DllImport("user32.dll")]
        public static extern bool IsWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsZoomed(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll")]
        public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetWindowPos(
            IntPtr hWnd,
            IntPtr hWndInsertAfter,
            int X,
            int Y,
            int cx,
            int cy,
            uint uFlags);

        [DllImport("user32.dll")]
        public static extern bool EnumChildWindows(IntPtr hWndParent, EnumWindowsProc lpEnumFunc, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool BringWindowToTop(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern void SwitchToThisWindow(IntPtr hWnd, bool fAltTab);

        [DllImport("user32.dll")]
        public static extern IntPtr WindowFromPoint(POINT Point);

        [DllImport("user32.dll")]
        public static extern IntPtr GetAncestor(IntPtr hwnd, uint gaFlags);

        public const uint GW_OWNER = 4;

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);

        [DllImport("user32.dll")]
        public static extern IntPtr GetLastActivePopup(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsWindowEnabled(IntPtr hWnd);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

        [DllImport("user32.dll")]
        public static extern bool ScreenToClient(IntPtr hWnd, ref POINT lpPoint);

        [DllImport("user32.dll")]
        public static extern IntPtr ChildWindowFromPointEx(IntPtr hwndParent, POINT pt, uint uFlags);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetWindowTextLength(IntPtr hWnd);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

        [DllImport("user32.dll")]
        public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr SendMessageTimeout(
            IntPtr hWnd,
            uint Msg,
            IntPtr wParam,
            string lParam,
            uint fuFlags,
            uint uTimeout,
            out IntPtr lpdwResult);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr SendMessageTimeout(
            IntPtr hWnd,
            uint Msg,
            IntPtr wParam,
            StringBuilder lParam,
            uint fuFlags,
            uint uTimeout,
            out IntPtr lpdwResult);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr SendMessageTimeout(
            IntPtr hWnd,
            uint Msg,
            IntPtr wParam,
            IntPtr lParam,
            uint fuFlags,
            uint uTimeout,
            out IntPtr lpdwResult);

        [DllImport("user32.dll")]
        public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool GetCursorPos(out POINT lpPoint);

        [DllImport("user32.dll")]
        public static extern bool SetCursorPos(int X, int Y);

        [DllImport("user32.dll")]
        public static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);

        [DllImport("user32.dll")]
        public static extern uint MapVirtualKeyW(uint uCode, uint uMapType);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr GetDC(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern IntPtr CreateCompatibleDC(IntPtr hdc);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern IntPtr CreateCompatibleBitmap(IntPtr hdc, int cx, int cy);

        [DllImport("gdi32.dll")]
        public static extern IntPtr SelectObject(IntPtr hdc, IntPtr h);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern bool BitBlt(
            IntPtr hdc,
            int x,
            int y,
            int cx,
            int cy,
            IntPtr hdcSrc,
            int x1,
            int y1,
            uint rop);

        [DllImport("gdi32.dll")]
        public static extern bool DeleteObject(IntPtr ho);

        [DllImport("gdi32.dll")]
        public static extern bool DeleteDC(IntPtr hdc);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern int GetDIBits(
            IntPtr hdc,
            IntPtr hbm,
            uint start,
            uint cLines,
            IntPtr lpvBits,
            ref BITMAPINFO lpbmi,
            uint usage);

        [DllImport("dwmapi.dll")]
        public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out int pvAttribute, int cbAttribute);

        public static string GetWindowTitle(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return "";
            int len = GetWindowTextLength(hwnd);
            if (len <= 0) return "";
            StringBuilder sb = new StringBuilder(len + 2);
            GetWindowText(hwnd, sb, sb.Capacity);
            return sb.ToString();
        }

        public static string GetControlWin32Text(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !IsWindow(hwnd)) return "";
            IntPtr lenPtr = IntPtr.Zero;
            IntPtr okLen = SendMessageTimeout(hwnd, WM_GETTEXTLENGTH, IntPtr.Zero, IntPtr.Zero, SMTO_ABORTIFHUNG, 500, out lenPtr);
            if (okLen != IntPtr.Zero)
            {
                int len = lenPtr.ToInt32();
                if (len > 0 && len < 65536)
                {
                    StringBuilder sb = new StringBuilder(len + 2);
                    IntPtr copied = IntPtr.Zero;
                    IntPtr okTxt = SendMessageTimeout(hwnd, WM_GETTEXT, new IntPtr(sb.Capacity), sb, SMTO_ABORTIFHUNG, 500, out copied);
                    if (okTxt != IntPtr.Zero)
                    {
                        return sb.ToString();
                    }
                }
                else if (len == 0)
                {
                    return "";
                }
            }
            return GetWindowTitle(hwnd);
        }

        public static string GetWindowClass(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return "";
            StringBuilder sb = new StringBuilder(256);
            GetClassName(hwnd, sb, sb.Capacity);
            return sb.ToString();
        }

        public static bool IsWindowCloaked(IntPtr hwnd)
        {
            int cloaked = 0;
            int hr = DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, out cloaked, sizeof(int));
            return hr == 0 && cloaked != 0;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_BASIC_INFORMATION
        {
            public IntPtr ExitStatus;
            public IntPtr PebBaseAddress;
            public UIntPtr AffinityMask;
            public IntPtr BasePriority;
            public UIntPtr UniqueProcessId;
            public UIntPtr InheritedFromUniqueProcessId;
        }

        [DllImport("ntdll.dll")]
        public static extern int NtQueryInformationProcess(
            IntPtr processHandle,
            int processInformationClass,
            ref PROCESS_BASIC_INFORMATION processInformation,
            int processInformationLength,
            out int returnLength);

        public static uint GetParentProcessId(uint pid)
        {
            if (pid == 0) return 0;
            IntPtr hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (hProc == IntPtr.Zero)
            {
                return 0;
            }
            try
            {
                PROCESS_BASIC_INFORMATION pbi = new PROCESS_BASIC_INFORMATION();
                int retLen = 0;
                int status = NtQueryInformationProcess(
                    hProc,
                    0,
                    ref pbi,
                    Marshal.SizeOf(typeof(PROCESS_BASIC_INFORMATION)),
                    out retLen);
                if (status == 0)
                {
                    ulong ppid = pbi.InheritedFromUniqueProcessId.ToUInt64();
                    if (ppid > 0 && ppid <= uint.MaxValue)
                    {
                        return (uint)ppid;
                    }
                }
                return 0;
            }
            catch
            {
                return 0;
            }
            finally
            {
                CloseHandle(hProc);
            }
        }

        public static string QueryProcessExePath(uint pid)
        {
            if (pid == 0) return "";
            IntPtr hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (hProc == IntPtr.Zero)
            {
                return "";
            }
            try
            {
                StringBuilder sb = new StringBuilder(1024);
                uint size = (uint)sb.Capacity;
                if (QueryFullProcessImageNameW(hProc, 0, sb, ref size))
                {
                    return sb.ToString();
                }
                return "";
            }
            finally
            {
                CloseHandle(hProc);
            }
        }

        public static string GetDesktopName(IntPtr hDesktop)
        {
            if (hDesktop == IntPtr.Zero) return "";
            StringBuilder sb = new StringBuilder(256);
            uint needed = 0;
            if (GetUserObjectInformationW(hDesktop, UOI_NAME, sb, (uint)(sb.Capacity * 2), out needed))
            {
                return (sb.ToString() ?? "").Trim();
            }
            return "";
        }


        public const int WH_KEYBOARD_LL = 13;
        public const uint WM_SYSKEYDOWN = 0x0104;
        public const uint WM_SYSKEYUP = 0x0105;
        public const uint WM_MOUSEWHEEL = 0x020A;
        public const uint WM_CONTEXTMENU = 0x007B;
        public const uint WM_QUIT = 0x0012;

        public const ushort VK_LBUTTON = 0x01;
        public const ushort VK_BACK = 0x08;
        public const ushort VK_TAB = 0x09;
        public const ushort VK_PAUSE = 0x13;
        public const ushort VK_ESCAPE = 0x1B;
        public const ushort VK_DELETE = 0x2E;

        public const uint LLKHF_LOWER_IL_INJECTED = 0x00000002;
        public const uint LLKHF_INJECTED = 0x00000010;

        public const uint MOUSEEVENTF_MOVE = 0x0001;
        public const uint MOUSEEVENTF_WHEEL = 0x0800;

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
        public struct MSG
        {
            public IntPtr hwnd;
            public uint message;
            public IntPtr wParam;
            public IntPtr lParam;
            public uint time;
            public POINT pt;
        }

        public delegate IntPtr LowLevelKeyboardProc(int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
        public static extern IntPtr SetWindowsHookEx(int idHook, LowLevelKeyboardProc lpfn, IntPtr hMod, uint dwThreadId);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool UnhookWindowsHookEx(IntPtr hhk);

        [DllImport("user32.dll")]
        public static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr GetModuleHandle(string lpModuleName);

        [DllImport("user32.dll")]
        public static extern int GetMessage(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax);

        [DllImport("user32.dll")]
        public static extern bool TranslateMessage(ref MSG lpMsg);

        [DllImport("user32.dll")]
        public static extern IntPtr DispatchMessage(ref MSG lpMsg);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool PostThreadMessage(uint idThread, uint Msg, IntPtr wParam, IntPtr lParam);

        public const uint EVENT_SYSTEM_FOREGROUND = 0x0003;
        public const uint EVENT_OBJECT_SHOW = 0x8002;
        public const uint WINEVENT_OUTOFCONTEXT = 0x0000;
        public const uint PM_NOREMOVE = 0x0000;

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate void WinEventDelegate(
            IntPtr hWinEventHook,
            uint eventType,
            IntPtr hwnd,
            int idObject,
            int idChild,
            uint dwEventThread,
            uint dwmsEventTime);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr SetWinEventHook(
            uint eventMin,
            uint eventMax,
            IntPtr hmodWinEventProc,
            WinEventDelegate lpfnWinEventProc,
            uint idProcess,
            uint idThread,
            uint dwFlags);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool UnhookWinEvent(IntPtr hWinEventHook);

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool PeekMessage(
            out MSG lpMsg,
            IntPtr hWnd,
            uint wMsgFilterMin,
            uint wMsgFilterMax,
            uint wRemoveMsg);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr FindWindowExW(IntPtr hWndParent, IntPtr hWndChildAfter, string lpszClass, string lpszWindow);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern int GetWindowLongW(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern short VkKeyScanW(char ch);

        [DllImport("winmm.dll", SetLastError = false)]
        public static extern uint timeBeginPeriod(uint uPeriod);

        [DllImport("winmm.dll", SetLastError = false)]
        public static extern uint timeEndPeriod(uint uPeriod);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr GetProcessWindowStation();

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct STARTUPINFOW
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX;
            public int dwY;
            public int dwXSize;
            public int dwYSize;
            public int dwXCountChars;
            public int dwYCountChars;
            public int dwFillAttribute;
            public int dwFlags;
            public short wShowWindow;
            public short cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_INFORMATION
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public uint dwProcessId;
            public uint dwThreadId;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool CreateProcessW(
            string lpApplicationName,
            StringBuilder lpCommandLine,
            IntPtr lpProcessAttributes,
            IntPtr lpThreadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool bInheritHandles,
            uint dwCreationFlags,
            IntPtr lpEnvironment,
            string lpCurrentDirectory,
            ref STARTUPINFOW lpStartupInfo,
            out PROCESS_INFORMATION lpProcessInformation);

        public static string GetInteractiveDesktopTargetPath()
        {
            string winstaName = "";
            try
            {
                IntPtr hWinsta = GetProcessWindowStation();
                if (hWinsta != IntPtr.Zero)
                {
                    winstaName = GetDesktopName(hWinsta);
                }
            }
            catch { }
            if (string.IsNullOrEmpty(winstaName)) winstaName = "WinSta0";

            string deskName = "";
            IntPtr hDesk = IntPtr.Zero;
            try
            {
                hDesk = OpenInputDesktop(0, false, DESKTOP_READOBJECTS);
                if (hDesk != IntPtr.Zero)
                {
                    deskName = GetDesktopName(hDesk);
                }
            }
            catch { }
            finally
            {
                if (hDesk != IntPtr.Zero)
                {
                    try { CloseDesktop(hDesk); } catch { }
                }
            }
            if (string.IsNullOrEmpty(deskName)) deskName = "Default";
            return winstaName + "\\" + deskName;
        }

        public static bool TryCreateProcessOnInteractiveDesktop(string command, string argsStr, out int startedPid, short showWindowCmd = (short)SW_SHOWNORMAL)
        {
            IntPtr hProc;
            bool ok = TryCreateProcessOnInteractiveDesktop(command, argsStr, out startedPid, out hProc, showWindowCmd);
            if (hProc != IntPtr.Zero) CloseHandle(hProc);
            return ok;
        }

        public static bool TryCreateProcessOnInteractiveDesktop(string command, string argsStr, out int startedPid, out IntPtr hProcess, short showWindowCmd = (short)SW_SHOWNORMAL)
        {
            startedPid = 0;
            hProcess = IntPtr.Zero;
            if (string.IsNullOrWhiteSpace(command)) return false;

            string trimmed = command.Trim();
            string quotedCmd = trimmed;
            if (!(trimmed.Length >= 2 && trimmed[0] == '"' && trimmed[trimmed.Length - 1] == '"') &&
                trimmed.IndexOf(' ') >= 0)
            {
                quotedCmd = "\"" + trimmed.Trim('"') + "\"";
            }

            string fullCmd = string.IsNullOrWhiteSpace(argsStr)
                ? quotedCmd
                : (quotedCmd + " " + argsStr.Trim());

            STARTUPINFOW si = new STARTUPINFOW();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFOW));
            si.lpDesktop = GetInteractiveDesktopTargetPath();
            si.dwFlags = STARTF_USESHOWWINDOW;
            si.wShowWindow = showWindowCmd;

            PROCESS_INFORMATION pi;
            StringBuilder cmdBuf = new StringBuilder(fullCmd);
            bool ok = CreateProcessW(
                null,
                cmdBuf,
                IntPtr.Zero,
                IntPtr.Zero,
                false,
                CREATE_NEW_CONSOLE,
                IntPtr.Zero,
                null,
                ref si,
                out pi);
            if (!ok)
            {
                return false;
            }
            startedPid = (int)pi.dwProcessId;
            hProcess = pi.hProcess;
            if (pi.hThread != IntPtr.Zero) CloseHandle(pi.hThread);
            return true;
        }

        [DllImport("user32.dll")]
        public static extern short GetAsyncKeyState(int vKey);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool AllowSetForegroundWindow(uint dwProcessId);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern uint GetProcessId(IntPtr hProcess);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct SHELLEXECUTEINFOW
        {
            public int cbSize;
            public uint fMask;
            public IntPtr hwnd;
            public string lpVerb;
            public string lpFile;
            public string lpParameters;
            public string lpDirectory;
            public int nShow;
            public IntPtr hInstApp;
            public IntPtr lpIDList;
            public string lpClass;
            public IntPtr hkeyClass;
            public uint dwHotKey;
            public IntPtr hIconOrMonitor;
            public IntPtr hProcess;
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool ShellExecuteExW(ref SHELLEXECUTEINFOW lpExecInfo);

        public static string TryResolveAppPath(string command)
        {
            if (string.IsNullOrWhiteSpace(command)) return null;
            string raw = command.Trim().Trim('"').Trim();
            if (raw.Length == 0) return null;
            if (raw.IndexOf('\\') >= 0 || raw.IndexOf('/') >= 0 || raw.IndexOf(':') >= 0)
            {
                return null;
            }
            try
            {
                if (File.Exists(raw))
                {
                    return Path.GetFullPath(raw);
                }
            }
            catch { }

            string[] candidates = raw.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)
                ? new string[] { raw }
                : new string[] { raw + ".exe", raw };

            Microsoft.Win32.RegistryKey[] roots = new Microsoft.Win32.RegistryKey[]
            {
                Microsoft.Win32.Registry.CurrentUser,
                Microsoft.Win32.Registry.LocalMachine
            };

            for (int r = 0; r < roots.Length; r++)
            {
                for (int c = 0; c < candidates.Length; c++)
                {
                    try
                    {
                        string subPath = @"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\" + candidates[c];
                        using (Microsoft.Win32.RegistryKey key = roots[r].OpenSubKey(subPath, false))
                        {
                            if (key == null) continue;
                            object val = key.GetValue("");
                            if (val == null) continue;
                            string resolved = val.ToString().Trim().Trim('"').Trim();
                            if (resolved.Length == 0) continue;
                            resolved = Environment.ExpandEnvironmentVariables(resolved);
                            if (File.Exists(resolved))
                            {
                                return resolved;
                            }
                        }
                    }
                    catch
                    {
                    }
                }
            }
            return null;
        }

        public static bool TryShellExecuteNoActivate(string file, string argsStr, int showWindowCmd, out int startedPid)
        {
            IntPtr hProc;
            bool ok = TryShellExecuteNoActivate(file, argsStr, showWindowCmd, out startedPid, out hProc);
            if (hProc != IntPtr.Zero) CloseHandle(hProc);
            return ok;
        }

        public static bool TryShellExecuteNoActivate(string file, string argsStr, int showWindowCmd, out int startedPid, out IntPtr hProcess)
        {
            startedPid = 0;
            hProcess = IntPtr.Zero;
            if (string.IsNullOrWhiteSpace(file)) return false;
            try
            {
                SHELLEXECUTEINFOW sei = new SHELLEXECUTEINFOW();
                sei.cbSize = Marshal.SizeOf(typeof(SHELLEXECUTEINFOW));
                sei.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI;
                sei.hwnd = IntPtr.Zero;
                sei.lpVerb = "open";
                sei.lpFile = file.Trim().Trim('"');
                sei.lpParameters = string.IsNullOrWhiteSpace(argsStr) ? null : argsStr.Trim();
                sei.lpDirectory = null;
                sei.nShow = showWindowCmd;

                if (!ShellExecuteExW(ref sei))
                {
                    return false;
                }
                if (sei.hProcess != IntPtr.Zero)
                {
                    uint pid = GetProcessId(sei.hProcess);
                    if (pid != 0)
                    {
                        startedPid = (int)pid;
                    }
                    hProcess = sei.hProcess;
                }
                return true;
            }
            catch
            {
                if (hProcess != IntPtr.Zero)
                {
                    try { CloseHandle(hProcess); } catch { }
                    hProcess = IntPtr.Zero;
                }
                return false;
            }
        }

        public static void DemoteWindowToBottomAsync(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !IsWindow(hwnd)) return;
            try
            {
                int exStyle = GetWindowLongW(hwnd, GWL_EXSTYLE);
                if ((exStyle & WS_EX_TOPMOST) != 0)
                {
                    SetWindowPos(
                        hwnd,
                        HWND_NOTOPMOST,
                        0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
                }
                SetWindowPos(
                    hwnd,
                    HWND_BOTTOM,
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
            }
            catch
            {
            }
        }

        public static bool IsForegroundMatchingWindow(IntPtr fg, IntPtr targetHwnd)
        {
            if (fg == IntPtr.Zero || targetHwnd == IntPtr.Zero) return false;
            if (fg == targetHwnd) return true;
            try
            {
                IntPtr root = GetAncestor(fg, GA_ROOT);
                if (root == targetHwnd) return true;
            }
            catch { }
            return false;
        }

        public static bool RestoreForegroundWindowSafe(IntPtr targetHwnd, bool allowAltUnlock = false, bool allowTopmostBounce = false)
        {
            if (targetHwnd == IntPtr.Zero || !IsWindow(targetHwnd) || !IsWindowVisible(targetHwnd))
            {
                return false;
            }
            try
            {
                const uint SWP_SHOWWINDOW_FLAG = 0x0040;
                IntPtr currentFg = GetForegroundWindow();
                if (IsForegroundMatchingWindow(currentFg, targetHwnd))
                {
                    SetWindowPos(targetHwnd, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW_FLAG);
                    return true;
                }
                uint dummyPid = 0;
                uint targetPid = 0;
                uint fgTid = currentFg != IntPtr.Zero ? GetWindowThreadProcessId(currentFg, out dummyPid) : 0;
                uint targetTid = GetWindowThreadProcessId(targetHwnd, out targetPid);
                uint curTid = GetCurrentThreadId();
                bool attachedFg = false;
                bool attachedTarget = false;
                try
                {
                    if (fgTid != 0 && fgTid != curTid)
                    {
                        attachedFg = AttachThreadInput(curTid, fgTid, true);
                    }
                    if (targetTid != 0 && targetTid != curTid && targetTid != fgTid)
                    {
                        attachedTarget = AttachThreadInput(curTid, targetTid, true);
                    }
                    SetWindowPos(targetHwnd, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW_FLAG);
                    SetForegroundWindow(targetHwnd);
                    if (IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                    {
                        return true;
                    }
                    AllowSetForegroundWindow(targetPid != 0 ? targetPid : ASFW_ANY);
                    BringWindowToTop(targetHwnd);
                    SetForegroundWindow(targetHwnd);
                    if (IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                    {
                        return true;
                    }
                }
                finally
                {
                    if (attachedTarget)
                    {
                        try { AttachThreadInput(curTid, targetTid, false); } catch { }
                    }
                    if (attachedFg)
                    {
                        try { AttachThreadInput(curTid, fgTid, false); } catch { }
                    }
                }

                if (!IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                {
                    SwitchToThisWindow(targetHwnd, true);
                }
                if (IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                {
                    return true;
                }

                if (allowAltUnlock)
                {
                    bool altHeld =
                        (GetAsyncKeyState(VK_MENU) & 0x8000) != 0 ||
                        (GetAsyncKeyState(VK_LMENU) & 0x8000) != 0 ||
                        (GetAsyncKeyState(VK_RMENU) & 0x8000) != 0;
                    if (!altHeld)
                    {
                        INPUT[] altTap = new INPUT[2];
                        altTap[0].type = INPUT_KEYBOARD;
                        altTap[0].U.ki.wVk = VK_MENU;
                        altTap[0].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                        altTap[1].type = INPUT_KEYBOARD;
                        altTap[1].U.ki.wVk = VK_MENU;
                        altTap[1].U.ki.dwFlags = KEYEVENTF_KEYUP;
                        altTap[1].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                        SendInput(2, altTap, Marshal.SizeOf(typeof(INPUT)));

                        SetWindowPos(targetHwnd, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW_FLAG);
                        BringWindowToTop(targetHwnd);
                        SetForegroundWindow(targetHwnd);

                        Stopwatch pollSw = Stopwatch.StartNew();
                        while (pollSw.ElapsedMilliseconds < 120)
                        {
                            if (IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                            {
                                return true;
                            }
                            Thread.Sleep(20);
                        }
                    }
                }

                if (allowTopmostBounce && !IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                {
                    int exStyle = GetWindowLongW(targetHwnd, GWL_EXSTYLE);
                    bool wasTopMost = (exStyle & WS_EX_TOPMOST) != 0;
                    if (!wasTopMost)
                    {
                        SetWindowPos(targetHwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW_FLAG);
                        SetWindowPos(targetHwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW_FLAG);
                    }
                    else
                    {
                        SetWindowPos(targetHwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW_FLAG);
                    }
                    AllowSetForegroundWindow(targetPid != 0 ? targetPid : ASFW_ANY);
                    BringWindowToTop(targetHwnd);
                    SetForegroundWindow(targetHwnd);

                    Stopwatch bounceSw = Stopwatch.StartNew();
                    while (bounceSw.ElapsedMilliseconds < 100)
                    {
                        if (IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd))
                        {
                            return true;
                        }
                        Thread.Sleep(20);
                    }
                }

                return IsForegroundMatchingWindow(GetForegroundWindow(), targetHwnd);
            }
            catch
            {
                return false;
            }
        }

        public static IntPtr MakeLParam(int loWord, int hiWord)
        {
            return (IntPtr)(((hiWord & 0xFFFF) << 16) | (loWord & 0xFFFF));
        }

        public static IntPtr MakeWParam(int loWord, int hiWord)
        {
            return (IntPtr)(((hiWord & 0xFFFF) << 16) | (loWord & 0xFFFF));
        }

        // --- Process Readiness & Quiescence Probing (Headless/Tray Launch Detection) ---
        public const uint PROCESS_QUERY_INFORMATION = 0x0400;
        public const uint SYNCHRONIZE = 0x00100000;
        public const uint STILL_ACTIVE = 259;
        public const uint WAIT_OBJECT_0 = 0x00000000;
        public const uint WAIT_TIMEOUT = 0x00000102;
        public const uint WAIT_FAILED = 0xFFFFFFFF;
        public const uint GR_GDIOBJECTS = 0;
        public const uint GR_USEROBJECTS = 1;
        public const uint TH32CS_SNAPPROCESS = 0x00000002;
        public static readonly IntPtr HWND_MESSAGE = new IntPtr(-3);
        public static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);

        [StructLayout(LayoutKind.Sequential)]
        public struct FILETIME
        {
            public uint dwLowDateTime;
            public uint dwHighDateTime;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct PROCESSENTRY32W
        {
            public uint dwSize;
            public uint cntUsage;
            public uint th32ProcessID;
            public IntPtr th32DefaultHeapID;
            public uint th32ModuleID;
            public uint cntThreads;
            public uint th32ParentProcessID;
            public int pcPriClassBase;
            public uint dwFlags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
            public string szExeFile;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool GetProcessTimes(
            IntPtr hProcess,
            out FILETIME lpCreationTime,
            out FILETIME lpExitTime,
            out FILETIME lpKernelTime,
            out FILETIME lpUserTime);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool GetProcessIoCounters(IntPtr hProcess, out IO_COUNTERS lpIoCounters);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern IntPtr CreateToolhelp32Snapshot(uint dwFlags, uint th32ProcessID);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool Process32FirstW(IntPtr hSnapshot, ref PROCESSENTRY32W lppe);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool Process32NextW(IntPtr hSnapshot, ref PROCESSENTRY32W lppe);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern uint WaitForInputIdle(IntPtr hProcess, uint dwMilliseconds);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern uint GetGuiResources(IntPtr hProcess, uint uiFlags);

        public struct ProcessLaunchProbe
        {
            public bool IsAlive;
            public uint ExitCode;
            public uint InputIdleStatus;
            public bool AllTreeIdle;
            public bool AllPureNonGui;
            public int ChildCount;
            public int TreeThreadCount;
            public long TreeCpuMs;
            public ulong TreeIoBytes;
            public uint UserObjects;
            public uint GdiObjects;
            public uint TreeUserObjects;
            public uint TreeGdiObjects;
            public HashSet<uint> TreePids;
        }

        private static IntPtr OpenProcessForProbe(uint pid)
        {
            IntPtr h = OpenProcess(PROCESS_QUERY_INFORMATION | SYNCHRONIZE, false, pid);
            if (h != IntPtr.Zero) return h;
            h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, false, pid);
            if (h != IntPtr.Zero) return h;
            return OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        }

        private static void AccumulateProcessMetrics(IntPtr hProc, ref long cpuMs, ref ulong ioBytes)
        {
            if (hProc == IntPtr.Zero) return;
            FILETIME ftCreate, ftExit, ftKernel, ftUser;
            if (GetProcessTimes(hProc, out ftCreate, out ftExit, out ftKernel, out ftUser))
            {
                ulong k = (((ulong)ftKernel.dwHighDateTime) << 32) | ftKernel.dwLowDateTime;
                ulong u = (((ulong)ftUser.dwHighDateTime) << 32) | ftUser.dwLowDateTime;
                cpuMs += (long)((k + u) / 10000UL);
            }
            IO_COUNTERS io;
            if (GetProcessIoCounters(hProc, out io))
            {
                ioBytes += io.ReadTransferCount + io.WriteTransferCount + io.OtherTransferCount;
            }
        }

        public static ProcessLaunchProbe ProbeProcessLaunchState(int rootPid, IntPtr hRootOverride)
        {
            ProcessLaunchProbe probe = new ProcessLaunchProbe();
            probe.InputIdleStatus = WAIT_FAILED;
            if (rootPid <= 0 && hRootOverride == IntPtr.Zero) return probe;

            uint rootU = (uint)Math.Max(0, rootPid);
            Dictionary<uint, List<uint>> childrenByParent = new Dictionary<uint, List<uint>>();
            Dictionary<uint, uint> threadsByPid = new Dictionary<uint, uint>();

            IntPtr snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            if (snap != IntPtr.Zero && snap != INVALID_HANDLE_VALUE)
            {
                try
                {
                    PROCESSENTRY32W pe = new PROCESSENTRY32W();
                    pe.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
                    if (Process32FirstW(snap, ref pe))
                    {
                        do
                        {
                            threadsByPid[pe.th32ProcessID] = pe.cntThreads;
                            if (pe.th32ProcessID != pe.th32ParentProcessID)
                            {
                                List<uint> list;
                                if (!childrenByParent.TryGetValue(pe.th32ParentProcessID, out list))
                                {
                                    list = new List<uint>();
                                    childrenByParent[pe.th32ParentProcessID] = list;
                                }
                                list.Add(pe.th32ProcessID);
                            }
                        }
                        while (Process32NextW(snap, ref pe));
                    }
                }
                catch { }
                finally
                {
                    CloseHandle(snap);
                }
            }

            List<uint> descendants = new List<uint>();
            if (rootU > 0)
            {
                HashSet<uint> visited = new HashSet<uint>();
                visited.Add(rootU);
                Queue<uint> queue = new Queue<uint>();
                queue.Enqueue(rootU);
                while (queue.Count > 0)
                {
                    uint cur = queue.Dequeue();
                    List<uint> kids;
                    if (childrenByParent.TryGetValue(cur, out kids))
                    {
                        for (int i = 0; i < kids.Count; i++)
                        {
                            uint kid = kids[i];
                            if (visited.Add(kid))
                            {
                                descendants.Add(kid);
                                queue.Enqueue(kid);
                            }
                        }
                    }
                }
            }
            probe.ChildCount = descendants.Count;
            probe.TreePids = new HashSet<uint>();
            bool allIdle = true;
            bool allPureNonGui = true;

            bool ownsRootHandle = (hRootOverride == IntPtr.Zero);
            IntPtr hRoot = ownsRootHandle ? OpenProcessForProbe(rootU) : hRootOverride;
            if (hRoot != IntPtr.Zero)
            {
                try
                {
                    uint exitCode = 0;
                    if (GetExitCodeProcess(hRoot, out exitCode))
                    {
                        probe.ExitCode = exitCode;
                        probe.IsAlive = (exitCode == STILL_ACTIVE);
                    }
                    if (probe.IsAlive)
                    {
                        if (rootU > 0) probe.TreePids.Add(rootU);
                        probe.InputIdleStatus = WaitForInputIdle(hRoot, 0);
                        probe.UserObjects = GetGuiResources(hRoot, GR_USEROBJECTS);
                        probe.GdiObjects = GetGuiResources(hRoot, GR_GDIOBJECTS);
                        probe.TreeUserObjects += probe.UserObjects;
                        probe.TreeGdiObjects += probe.GdiObjects;
                        bool rootPureNonGui = (probe.InputIdleStatus == WAIT_FAILED && probe.UserObjects == 0);
                        bool rootIdle = (probe.InputIdleStatus == WAIT_OBJECT_0) || rootPureNonGui;
                        allIdle = allIdle && rootIdle;
                        allPureNonGui = allPureNonGui && rootPureNonGui;
                        uint rootThreads;
                        if (threadsByPid.TryGetValue(rootU, out rootThreads))
                        {
                            probe.TreeThreadCount += (int)rootThreads;
                        }
                        AccumulateProcessMetrics(hRoot, ref probe.TreeCpuMs, ref probe.TreeIoBytes);
                    }
                }
                catch
                {
                    allIdle = false;
                    allPureNonGui = false;
                }
                finally
                {
                    if (ownsRootHandle)
                    {
                        CloseHandle(hRoot);
                    }
                }
            }
            else
            {
                allIdle = false;
                allPureNonGui = false;
            }

            for (int i = 0; i < descendants.Count; i++)
            {
                uint dPid = descendants[i];
                probe.TreePids.Add(dPid);
                uint dThreads;
                if (threadsByPid.TryGetValue(dPid, out dThreads))
                {
                    probe.TreeThreadCount += (int)dThreads;
                }
                IntPtr hDesc = OpenProcessForProbe(dPid);
                if (hDesc != IntPtr.Zero)
                {
                    try
                    {
                        uint dExit = 0;
                        bool dAlive = GetExitCodeProcess(hDesc, out dExit) && (dExit == STILL_ACTIVE);
                        if (dAlive)
                        {
                            uint dIdle = WaitForInputIdle(hDesc, 0);
                            uint dUser = GetGuiResources(hDesc, GR_USEROBJECTS);
                            uint dGdi = GetGuiResources(hDesc, GR_GDIOBJECTS);
                            probe.TreeUserObjects += dUser;
                            probe.TreeGdiObjects += dGdi;
                            bool dPureNonGui = (dIdle == WAIT_FAILED && dUser == 0);
                            bool dIsIdle = (dIdle == WAIT_OBJECT_0) || dPureNonGui;
                            allIdle = allIdle && dIsIdle;
                            allPureNonGui = allPureNonGui && dPureNonGui;
                            AccumulateProcessMetrics(hDesc, ref probe.TreeCpuMs, ref probe.TreeIoBytes);
                        }
                    }
                    catch
                    {
                        allIdle = false;
                        allPureNonGui = false;
                    }
                    finally
                    {
                        CloseHandle(hDesc);
                    }
                }
                else
                {
                    allIdle = false;
                    allPureNonGui = false;
                }
            }

            probe.AllTreeIdle = probe.IsAlive && allIdle;
            probe.AllPureNonGui = probe.IsAlive && allPureNonGui;
            return probe;
        }

        // ====================================================================
        // Windows 10 1809+ Synthetic Pointer Injection (PT_TOUCH / PT_PEN)
        // ====================================================================
        public const uint PT_TOUCH = 2u;
        public const uint PT_PEN = 3u;
        public const uint POINTER_FEEDBACK_DEFAULT = 1u;
        public const uint POINTER_FEEDBACK_INDIRECT = 2u;
        public const uint POINTER_FEEDBACK_NONE = 3u;

        public const uint POINTER_FLAG_NONE = 0x00000000u;
        public const uint POINTER_FLAG_NEW = 0x00000001u;
        public const uint POINTER_FLAG_INRANGE = 0x00000002u;
        public const uint POINTER_FLAG_INCONTACT = 0x00000004u;
        public const uint POINTER_FLAG_FIRSTBUTTON = 0x00000010u;
        public const uint POINTER_FLAG_SECONDBUTTON = 0x00000020u;
        public const uint POINTER_FLAG_PRIMARY = 0x00002000u;
        public const uint POINTER_FLAG_CONFIDENCE = 0x00004000u;
        public const uint POINTER_FLAG_DOWN = 0x00010000u;
        public const uint POINTER_FLAG_UPDATE = 0x00020000u;
        public const uint POINTER_FLAG_UP = 0x00040000u;

        public const uint TOUCH_MASK_CONTACTAREA = 0x00000004u;
        public const uint TOUCH_MASK_PRESSURE = 0x00000002u;
        public const uint PEN_MASK_PRESSURE = 0x00000001u;
        public const uint PEN_FLAG_BARREL = 0x00000001u;

        [StructLayout(LayoutKind.Sequential)]
        public struct POINTER_INFO
        {
            public uint pointerType;
            public uint pointerId;
            public uint frameId;
            public uint pointerFlags;
            public IntPtr sourceDevice;
            public IntPtr hwndTarget;
            public POINT ptPixelLocation;
            public POINT ptHimetricLocation;
            public POINT ptPixelLocationRaw;
            public POINT ptHimetricLocationRaw;
            public uint dwTime;
            public uint historyCount;
            public int InputData;
            public uint dwKeyStates;
            public ulong PerformanceCount;
            public int ButtonChangeType;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct POINTER_TOUCH_INFO
        {
            public POINTER_INFO pointerInfo;
            public uint touchFlags;
            public uint touchMask;
            public RECT rcContact;
            public RECT rcContactRaw;
            public uint orientation;
            public uint pressure;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct POINTER_PEN_INFO
        {
            public POINTER_INFO pointerInfo;
            public uint penFlags;
            public uint penMask;
            public uint pressure;
            public uint rotation;
            public int tiltX;
            public int tiltY;
        }

        [StructLayout(LayoutKind.Explicit, Size = 152)]
        public struct POINTER_TYPE_INFO
        {
            [FieldOffset(0)]
            public uint type;
            [FieldOffset(8)]
            public POINTER_TOUCH_INFO touchInfo;
            [FieldOffset(8)]
            public POINTER_PEN_INFO penInfo;
        }

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr CreateSyntheticPointerDevice(uint pointerType, uint maxCount, uint mode);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool InjectSyntheticPointerInput(IntPtr device, POINTER_TYPE_INFO[] pointerInfo, uint count);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern void DestroySyntheticPointerDevice(IntPtr device);

        // ====================================================================
        // Process Elevation / UIPI Diagnostics (Doctor)
        // ====================================================================
        public const uint TOKEN_QUERY = 0x0008u;
        public const int TokenElevation = 20;

        [StructLayout(LayoutKind.Sequential)]
        public struct TOKEN_ELEVATION
        {
            public uint TokenIsElevated;
        }

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool GetTokenInformation(
            IntPtr TokenHandle,
            int TokenInformationClass,
            out TOKEN_ELEVATION TokenInformation,
            int TokenInformationLength,
            out int ReturnLength);

        public static bool IsProcessElevated(uint pid, out bool accessDenied)
        {
            accessDenied = false;
            if (pid == 0) return false;
            IntPtr hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (hProc == IntPtr.Zero)
            {
                int err = Marshal.GetLastWin32Error();
                if (err == 5) accessDenied = true; // ERROR_ACCESS_DENIED
                return false;
            }
            try
            {
                IntPtr hToken = IntPtr.Zero;
                if (!OpenProcessToken(hProc, TOKEN_QUERY, out hToken) || hToken == IntPtr.Zero)
                {
                    int err = Marshal.GetLastWin32Error();
                    if (err == 5) accessDenied = true;
                    return false;
                }
                try
                {
                    TOKEN_ELEVATION elev;
                    int retLen = 0;
                    if (GetTokenInformation(hToken, TokenElevation, out elev, Marshal.SizeOf(typeof(TOKEN_ELEVATION)), out retLen))
                    {
                        return elev.TokenIsElevated != 0;
                    }
                    return false;
                }
                finally
                {
                    CloseHandle(hToken);
                }
            }
            finally
            {
                CloseHandle(hProc);
            }
        }
    }

}
