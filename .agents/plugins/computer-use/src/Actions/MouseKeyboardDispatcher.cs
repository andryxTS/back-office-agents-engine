// ============================================================================
// Module 7/9: Actions/MouseKeyboardDispatcher.cs
// Coordinate Clicks, Double/Right Click, Drag & Drop, Mouse Wheel, PostKeys & Physical SendInput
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
        private bool TryWin32PostKeys(
            IntPtr postHwnd,
            string text,
            bool pressEnter,
            bool pressEsc,
            int charDelayMs,
            out string methodUsed,
            out bool escSuppressed)
        {
            methodUsed = "None";
            escSuppressed = false;
            if (postHwnd == IntPtr.Zero || !NativeMethods.IsWindow(postHwnd))
            {
                return false;
            }

            bool containsEsc = pressEsc ||
                (!string.IsNullOrEmpty(text) &&
                 (text.IndexOf((char)27) >= 0 ||
                  text.IndexOf("{ESC}", StringComparison.OrdinalIgnoreCase) >= 0 ||
                  text.IndexOf("{ESCAPE}", StringComparison.OrdinalIgnoreCase) >= 0));

            if (containsEsc)
            {
                SetSuppressionEscHook(true);
                escSuppressed = true;
            }

            try
            {
                if (!string.IsNullOrEmpty(text))
                {
                    int i = 0;
                    while (i < text.Length)
                    {
                        if (IsPanicStopRequested()) return false;

                        if (text[i] == '{')
                        {
                            int closeIdx = text.IndexOf('}', i + 1);
                            if (closeIdx > i)
                            {
                                string token = text.Substring(i + 1, closeIdx - i - 1).Trim().ToUpperInvariant();
                                if (token == "ESC" || token == "ESCAPE")
                                {
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_ESCAPE), new IntPtr(0x00010001));
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_ESCAPE), new IntPtr(unchecked((long)0xC0010001L)));
                                    i = closeIdx + 1;
                                    continue;
                                }
                                else if (token == "ENTER" || token == "RETURN")
                                {
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_RETURN), new IntPtr(0x001C0001));
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_RETURN), new IntPtr(unchecked((long)0xC01C0001L)));
                                    i = closeIdx + 1;
                                    continue;
                                }
                                else if (token == "TAB")
                                {
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_TAB), new IntPtr(0x000F0001));
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_TAB), new IntPtr(unchecked((long)0xC00F0001L)));
                                    i = closeIdx + 1;
                                    continue;
                                }
                                else if (token == "BACKSPACE" || token == "BS")
                                {
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_BACK), new IntPtr(0x000E0001));
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_BACK), new IntPtr(unchecked((long)0xC00E0001L)));
                                    i = closeIdx + 1;
                                    continue;
                                }
                                else if (token == "DEL" || token == "DELETE")
                                {
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_DELETE), new IntPtr(0x01530001));
                                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_DELETE), new IntPtr(unchecked((long)0xC1530001L)));
                                    i = closeIdx + 1;
                                    continue;
                                }
                            }
                        }

                        char ch = text[i];
                        if (ch == '\r')
                        {
                            i++;
                            continue;
                        }
                        if (ch == '\n')
                        {
                            NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_RETURN), new IntPtr(0x001C0001));
                            NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_RETURN), new IntPtr(unchecked((long)0xC01C0001L)));
                        }
                        else if (ch == (char)27)
                        {
                            NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_ESCAPE), new IntPtr(0x00010001));
                            NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_ESCAPE), new IntPtr(unchecked((long)0xC0010001L)));
                        }
                        else
                        {
                            NativeMethods.PostMessage(postHwnd, NativeMethods.WM_CHAR, new IntPtr((int)ch), new IntPtr(1));
                        }
                        if (charDelayMs > 0 && charDelayMs <= 200)
                        {
                            Thread.Sleep(charDelayMs);
                        }
                        i++;
                    }
                }

                if (pressEsc)
                {
                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_ESCAPE), new IntPtr(0x00010001));
                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_ESCAPE), new IntPtr(unchecked((long)0xC0010001L)));
                }

                if (pressEnter)
                {
                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYDOWN, new IntPtr(NativeMethods.VK_RETURN), new IntPtr(0x001C0001));
                    NativeMethods.PostMessage(postHwnd, NativeMethods.WM_KEYUP, new IntPtr(NativeMethods.VK_RETURN), new IntPtr(unchecked((long)0xC01C0001L)));
                }

                EmitGhostCursorForElement(IntPtr.Zero, postHwnd, 4);
                methodUsed = "Win32_PostMessage_WM_CHAR";
                return true;
            }
            finally
            {
                if (containsEsc)
                {
                    Thread.Sleep(20);
                    SetSuppressionEscHook(false);
                }
            }
        }

        private static bool IsLikelyNonPostMessageWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return true;
            string cls = NativeMethods.GetWindowClass(hwnd);
            if (!string.IsNullOrEmpty(cls))
            {
                if (cls.StartsWith("Chrome_", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "WinUIDesktopWin32WindowClass", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Microsoft.UI.Content.DesktopChildSiteBridge", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Windows.UI.Core.CoreWindow", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "ApplicationFrameWindow", StringComparison.OrdinalIgnoreCase)) return true;
                if (cls.StartsWith("HwndWrapper[", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Windows.UI.Input.InputSite.WindowClass", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Windows.UI.Composition.DesktopWindowContentBridge", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "TopLevelWindowForOverflowXamlIsland", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Microsoft.UI.Content.PopupWindowSiteBridge", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Xaml_WindowedPopupClass", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Shell_TrayWnd", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "Shell_SecondaryTrayWnd", StringComparison.OrdinalIgnoreCase)) return true;
                if (string.Equals(cls, "#32768", StringComparison.Ordinal)) return true;
            }

            // Short-circuit child scan (max 40 children) for hosted Chromium/WebView2 surfaces
            bool hasChromiumChild = false;
            int visitedChildren = 0;
            const int maxChildrenToScan = 40;
            NativeMethods.EnumChildWindows(hwnd, delegate(IntPtr child, IntPtr lParamEnum)
            {
                visitedChildren++;
                string childCls = NativeMethods.GetWindowClass(child);
                if (!string.IsNullOrEmpty(childCls) &&
                    (childCls.StartsWith("Chrome_WidgetWin_", StringComparison.OrdinalIgnoreCase) ||
                     string.Equals(childCls, "Chrome_RenderWidgetHostHWND", StringComparison.OrdinalIgnoreCase)))
                {
                    hasChromiumChild = true;
                    return false;
                }
                return visitedChildren < maxChildrenToScan;
            }, IntPtr.Zero);

            return hasChromiumChild;
        }

        // --- Win32 PostMessage / SendMessageTimeout Fallbacks ---
        private bool TryWin32Click(IntPtr el, IntPtr elHwnd, IntPtr windowHwnd, out string methodUsed)
        {
            methodUsed = "None";
            if (elHwnd != IntPtr.Zero && NativeMethods.IsWindow(elHwnd))
            {
                string elClass = NativeMethods.GetWindowClass(elHwnd);
                if (string.Equals(elClass, "Button", StringComparison.OrdinalIgnoreCase))
                {
                    if (NativeMethods.PostMessage(elHwnd, NativeMethods.BM_CLICK, IntPtr.Zero, IntPtr.Zero))
                    {
                        EmitGhostCursorForElement(el, windowHwnd != IntPtr.Zero ? windowHwnd : elHwnd, 1);
                        methodUsed = "Win32_PostMessage_BM_CLICK";
                        return true;
                    }
                }
                if (!IsLikelyNonPostMessageWindow(elHwnd))
                {
                    NativeMethods.RECT elRcCtrl = el != IntPtr.Zero ? UiaCom.GetElementBounds(el) : new NativeMethods.RECT();
                    if (elRcCtrl.Right <= elRcCtrl.Left || elRcCtrl.Bottom <= elRcCtrl.Top)
                    {
                        NativeMethods.GetWindowRect(elHwnd, out elRcCtrl);
                    }
                    if (elRcCtrl.Right > elRcCtrl.Left && elRcCtrl.Bottom > elRcCtrl.Top)
                    {
                        NativeMethods.POINT ptCtrl = new NativeMethods.POINT();
                        ptCtrl.X = (elRcCtrl.Left + elRcCtrl.Right) / 2;
                        ptCtrl.Y = (elRcCtrl.Top + elRcCtrl.Bottom) / 2;
                        if (NativeMethods.ScreenToClient(elHwnd, ref ptCtrl) && ptCtrl.X >= 0 && ptCtrl.Y >= 0)
                        {
                            IntPtr lParamCtrl = NativeMethods.MakeLParam(ptCtrl.X, ptCtrl.Y);
                            bool dCtrl = NativeMethods.PostMessage(elHwnd, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParamCtrl);
                            Thread.Sleep(15);
                            bool uCtrl = NativeMethods.PostMessage(elHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParamCtrl);
                            if (dCtrl && uCtrl)
                            {
                                EmitGhostCursorPulse(windowHwnd != IntPtr.Zero ? windowHwnd : elHwnd, (elRcCtrl.Left + elRcCtrl.Right) / 2, (elRcCtrl.Top + elRcCtrl.Bottom) / 2, 1);
                                methodUsed = "Win32_PostMessage_WM_LBUTTON";
                                return true;
                            }
                        }
                    }
                }
            }

            if (el != IntPtr.Zero && windowHwnd != IntPtr.Zero && NativeMethods.IsWindow(windowHwnd))
            {
                NativeMethods.RECT elRc = UiaCom.GetElementBounds(el);
                if (elRc.Right > elRc.Left && elRc.Bottom > elRc.Top)
                {
                    int sx = (elRc.Left + elRc.Right) / 2;
                    int sy = (elRc.Top + elRc.Bottom) / 2;
                    NativeMethods.RECT winRc;
                    NativeMethods.GetWindowRect(windowHwnd, out winRc);
                    long winArea = (long)Math.Max(1, winRc.Right - winRc.Left) * (long)Math.Max(1, winRc.Bottom - winRc.Top);
                    IntPtr hitChild = ResolveChildWindowAtScreenPoint(windowHwnd, sx, sy, winArea);
                    if (IsLikelyNonPostMessageWindow(hitChild))
                    {
                        return false;
                    }
                    NativeMethods.POINT ptClient = new NativeMethods.POINT();
                    ptClient.X = sx;
                    ptClient.Y = sy;
                    if (NativeMethods.ScreenToClient(hitChild, ref ptClient) && ptClient.X >= 0 && ptClient.Y >= 0)
                    {
                        IntPtr lParam = NativeMethods.MakeLParam(ptClient.X, ptClient.Y);
                        bool d = NativeMethods.PostMessage(hitChild, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParam);
                        Thread.Sleep(15);
                        bool u = NativeMethods.PostMessage(hitChild, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParam);
                        if (d && u)
                        {
                            EmitGhostCursorPulse(windowHwnd, sx, sy, 1);
                            methodUsed = "Win32_PostMessage_WM_LBUTTON";
                            return true;
                        }
                    }
                }
            }
            return false;
        }

        private bool TryWin32SetText(IntPtr el, IntPtr elHwnd, string text, out string methodUsed)
        {
            methodUsed = "None";
            if (elHwnd == IntPtr.Zero || !NativeMethods.IsWindow(elHwnd))
            {
                return false;
            }
            IntPtr res = IntPtr.Zero;
            IntPtr ok = NativeMethods.SendMessageTimeout(
                elHwnd,
                NativeMethods.WM_SETTEXT,
                IntPtr.Zero,
                text ?? "",
                NativeMethods.SMTO_ABORTIFHUNG,
                2000,
                out res);
            if (ok != IntPtr.Zero)
            {
                EmitGhostCursorForElement(el, elHwnd, 4);
                methodUsed = "Win32_SendMessage_WM_SETTEXT";
                return true;
            }
            return false;
        }

        private bool ExecuteCoordinateClick(
            IntPtr targetHwnd,
            string clickMode,
            int relX,
            int relY,
            bool isScreenCoords,
            out IntPtr hitChildHwnd,
            out int outWinX,
            out int outWinY,
            out int outClientX,
            out int outClientY,
            out int outScreenX,
            out int outScreenY,
            out string methodUsed,
            out Dictionary<string, object> hitUiaInfo)
        {
            hitUiaInfo = null;
            NativeMethods.RECT winRect;
            NativeMethods.GetWindowRect(targetHwnd, out winRect);

            if (isScreenCoords)
            {
                outScreenX = relX;
                outScreenY = relY;
                outWinX = outScreenX - winRect.Left;
                outWinY = outScreenY - winRect.Top;
            }
            else
            {
                outWinX = relX;
                outWinY = relY;
                outScreenX = winRect.Left + outWinX;
                outScreenY = winRect.Top + outWinY;
            }

            int sx = outScreenX;
            int sy = outScreenY;
            int winW = Math.Max(1, winRect.Right - winRect.Left);
            int winH = Math.Max(1, winRect.Bottom - winRect.Top);
            long winArea = (long)winW * (long)winH;

            IntPtr bestChild = targetHwnd;
            long bestArea = winArea;

            NativeMethods.EnumChildWindows(targetHwnd, delegate(IntPtr child, IntPtr lParamEnum)
            {
                if (!NativeMethods.IsWindowVisible(child))
                {
                    return true;
                }
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(child, out rc))
                {
                    return true;
                }
                int cw = rc.Right - rc.Left;
                int ch = rc.Bottom - rc.Top;
                if (cw <= 0 || ch <= 0)
                {
                    return true;
                }
                if (sx >= rc.Left && sx < rc.Right && sy >= rc.Top && sy < rc.Bottom)
                {
                    long area = (long)cw * (long)ch;
                    if (area <= bestArea)
                    {
                        bestArea = area;
                        bestChild = child;
                    }
                }
                return true;
            }, IntPtr.Zero);

            NativeMethods.POINT ptParentClient = new NativeMethods.POINT();
            ptParentClient.X = sx;
            ptParentClient.Y = sy;
            if (NativeMethods.ScreenToClient(bestChild, ref ptParentClient))
            {
                uint cwpFlags = NativeMethods.CWP_SKIPINVISIBLE | NativeMethods.CWP_SKIPDISABLED | NativeMethods.CWP_SKIPTRANSPARENT;
                IntPtr subChild = NativeMethods.ChildWindowFromPointEx(bestChild, ptParentClient, cwpFlags);
                if (subChild != IntPtr.Zero && subChild != bestChild && NativeMethods.IsWindowVisible(subChild))
                {
                    NativeMethods.RECT subRc;
                    if (NativeMethods.GetWindowRect(subChild, out subRc))
                    {
                        int sw = subRc.Right - subRc.Left;
                        int sh = subRc.Bottom - subRc.Top;
                        if (sw > 0 && sh > 0)
                        {
                            long subArea = (long)sw * (long)sh;
                            if (subArea <= bestArea)
                            {
                                bestArea = subArea;
                                bestChild = subChild;
                            }
                        }
                    }
                }
            }

            hitChildHwnd = bestChild;

            NativeMethods.POINT ptClient = new NativeMethods.POINT();
            ptClient.X = outScreenX;
            ptClient.Y = outScreenY;
            NativeMethods.ScreenToClient(hitChildHwnd, ref ptClient);
            outClientX = ptClient.X;
            outClientY = ptClient.Y;

            IntPtr lParam = (IntPtr)(((outClientY & 0xFFFF) << 16) | (outClientX & 0xFFFF));

            if (clickMode == "click_at" || clickMode == "click")
            {
                string uiaMethod = null;
                if (TrySmartUiaClickAtPoint(targetHwnd, hitChildHwnd, outScreenX, outScreenY, winArea, out uiaMethod, out hitUiaInfo))
                {
                    NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_MOUSEMOVE, IntPtr.Zero, lParam);
                    EmitGhostCursorPulse(targetHwnd, outScreenX, outScreenY, 1);
                    methodUsed = uiaMethod + "+Win32_PostMessage_ClickAt";
                    return true;
                }
            }

            NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_MOUSEMOVE, IntPtr.Zero, lParam);


            if (clickMode == "right_click_at" || clickMode == "right_click")
            {
                bool rDown = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_RBUTTONDOWN, new IntPtr(NativeMethods.MK_RBUTTON), lParam);
                Thread.Sleep(15);
                bool rUp = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_RBUTTONUP, IntPtr.Zero, lParam);
                IntPtr screenLParam = NativeMethods.MakeLParam(outScreenX, outScreenY);
                NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_CONTEXTMENU, hitChildHwnd, screenLParam);
                methodUsed = "Win32_PostMessage_RightClickAt_WM_CONTEXTMENU";
                if (rDown && rUp) EmitGhostCursorPulse(targetHwnd, outScreenX, outScreenY, 3);
                return rDown && rUp;
            }
            else if (clickMode == "middle_click_at" || clickMode == "middle_click")
            {
                bool mDown = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_MBUTTONDOWN, new IntPtr(NativeMethods.MK_MBUTTON), lParam);
                Thread.Sleep(15);
                bool mUp = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_MBUTTONUP, IntPtr.Zero, lParam);
                methodUsed = "Win32_PostMessage_MiddleClickAt";
                if (mDown && mUp) EmitGhostCursorPulse(targetHwnd, outScreenX, outScreenY, 1);
                return mDown && mUp;
            }
            else if (clickMode == "double_click_at" || clickMode == "double_click")
            {
                bool d1 = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParam);
                bool u1 = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParam);
                Thread.Sleep(15);
                bool d2 = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONDBLCLK, new IntPtr(NativeMethods.MK_LBUTTON), lParam);
                bool u2 = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParam);
                methodUsed = "Win32_PostMessage_DoubleClickAt";
                if (d1 && u1 && d2 && u2) EmitGhostCursorPulse(targetHwnd, outScreenX, outScreenY, 2);
                return d1 && u1 && d2 && u2;
            }
            else
            {
                bool lDown = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParam);
                Thread.Sleep(15);
                bool lUp = NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lParam);
                methodUsed = "Win32_PostMessage_ClickAt";
                if (lDown && lUp) EmitGhostCursorPulse(targetHwnd, outScreenX, outScreenY, 1);
                return lDown && lUp;
            }
        }

        private static bool IsWindowPointUnoccludedForSyntheticPointer(IntPtr targetWindowHwnd, int screenX, int screenY)
        {
            if (targetWindowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetWindowHwnd)) return false;
            if (!NativeMethods.IsWindowVisible(targetWindowHwnd) || NativeMethods.IsIconic(targetWindowHwnd) || NativeMethods.IsWindowCloaked(targetWindowHwnd))
            {
                return false;
            }

            NativeMethods.RECT rc;
            if (!NativeMethods.GetWindowRect(targetWindowHwnd, out rc)) return false;
            if (screenX < rc.Left || screenX >= rc.Right || screenY < rc.Top || screenY >= rc.Bottom)
            {
                return false;
            }

            NativeMethods.POINT pt = new NativeMethods.POINT();
            pt.X = screenX;
            pt.Y = screenY;
            IntPtr hit = NativeMethods.WindowFromPoint(pt);
            if (hit == IntPtr.Zero) return false;
            if (hit == targetWindowHwnd) return true;

            IntPtr hitRoot = NativeMethods.GetAncestor(hit, NativeMethods.GA_ROOT);
            if (hitRoot == targetWindowHwnd) return true;

            uint targetPid = 0;
            uint hitPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetWindowHwnd, out targetPid);
            NativeMethods.GetWindowThreadProcessId(hit, out hitPid);
            if (targetPid != 0 && hitPid == targetPid) return true;

            return false;
        }

        private bool TrySyntheticPointerClick(
            IntPtr targetWindowHwnd,
            int screenX,
            int screenY,
            string clickMode,
            out string methodUsed,
            out bool focusChanged)
        {
            methodUsed = "None";
            focusChanged = false;
            if (!IsWindowPointUnoccludedForSyntheticPointer(targetWindowHwnd, screenX, screenY))
            {
                return false;
            }

            string mode = (clickMode ?? "click_at").Trim().ToLowerInvariant();
            bool isRight = (mode == "right_click_at" || mode == "right_click");
            bool isDouble = (mode == "double_click_at" || mode == "double_click");
            bool isMiddle = (mode == "middle_click_at" || mode == "middle_click");
            if (isMiddle)
            {
                return false;
            }

            IntPtr dev = EnsureSyntheticPointerDevice(isRight);
            if (dev == IntPtr.Zero)
            {
                return false;
            }

            IntPtr fgBefore = NativeMethods.GetForegroundWindow();
            try
            {
                if (isRight)
                {
                    NativeMethods.POINTER_TYPE_INFO[] down = new NativeMethods.POINTER_TYPE_INFO[1];
                    down[0].type = NativeMethods.PT_PEN;
                    down[0].penInfo.pointerInfo.pointerType = NativeMethods.PT_PEN;
                    down[0].penInfo.pointerInfo.pointerId = 1u;
                    down[0].penInfo.pointerInfo.pointerFlags =
                        NativeMethods.POINTER_FLAG_DOWN |
                        NativeMethods.POINTER_FLAG_INRANGE |
                        NativeMethods.POINTER_FLAG_INCONTACT |
                        NativeMethods.POINTER_FLAG_SECONDBUTTON;
                    down[0].penInfo.pointerInfo.ptPixelLocation.X = screenX;
                    down[0].penInfo.pointerInfo.ptPixelLocation.Y = screenY;
                    down[0].penInfo.penFlags = NativeMethods.PEN_FLAG_BARREL;
                    down[0].penInfo.penMask = NativeMethods.PEN_MASK_PRESSURE;
                    down[0].penInfo.pressure = 512u;

                    if (!NativeMethods.InjectSyntheticPointerInput(dev, down, 1u))
                    {
                        return false;
                    }
                    Thread.Sleep(20);

                    NativeMethods.POINTER_TYPE_INFO[] up = new NativeMethods.POINTER_TYPE_INFO[1];
                    up[0].type = NativeMethods.PT_PEN;
                    up[0].penInfo.pointerInfo.pointerType = NativeMethods.PT_PEN;
                    up[0].penInfo.pointerInfo.pointerId = 1u;
                    up[0].penInfo.pointerInfo.pointerFlags = NativeMethods.POINTER_FLAG_UP;
                    up[0].penInfo.pointerInfo.ptPixelLocation.X = screenX;
                    up[0].penInfo.pointerInfo.ptPixelLocation.Y = screenY;
                    up[0].penInfo.penFlags = NativeMethods.PEN_FLAG_BARREL;

                    if (!NativeMethods.InjectSyntheticPointerInput(dev, up, 1u))
                    {
                        return false;
                    }

                    Thread.Sleep(25);
                    IntPtr fgAfterPen = NativeMethods.GetForegroundWindow();
                    focusChanged = (fgBefore != IntPtr.Zero && fgAfterPen != fgBefore);
                    EmitGhostCursorPulse(targetWindowHwnd, screenX, screenY, 5);
                    methodUsed = "SyntheticPointer_Pen";
                    return true;
                }
                else
                {
                    int taps = isDouble ? 2 : 1;
                    for (int t = 0; t < taps; t++)
                    {
                        NativeMethods.POINTER_TYPE_INFO[] down = new NativeMethods.POINTER_TYPE_INFO[1];
                        down[0].type = NativeMethods.PT_TOUCH;
                        down[0].touchInfo.pointerInfo.pointerType = NativeMethods.PT_TOUCH;
                        down[0].touchInfo.pointerInfo.pointerId = 1u;
                        down[0].touchInfo.pointerInfo.pointerFlags =
                            NativeMethods.POINTER_FLAG_DOWN |
                            NativeMethods.POINTER_FLAG_INRANGE |
                            NativeMethods.POINTER_FLAG_INCONTACT |
                            NativeMethods.POINTER_FLAG_PRIMARY |
                            NativeMethods.POINTER_FLAG_CONFIDENCE;
                        down[0].touchInfo.pointerInfo.ptPixelLocation.X = screenX;
                        down[0].touchInfo.pointerInfo.ptPixelLocation.Y = screenY;
                        down[0].touchInfo.touchMask = NativeMethods.TOUCH_MASK_CONTACTAREA | NativeMethods.TOUCH_MASK_PRESSURE;
                        down[0].touchInfo.rcContact.Left = screenX - 2;
                        down[0].touchInfo.rcContact.Top = screenY - 2;
                        down[0].touchInfo.rcContact.Right = screenX + 2;
                        down[0].touchInfo.rcContact.Bottom = screenY + 2;
                        down[0].touchInfo.pressure = 512u;

                        if (!NativeMethods.InjectSyntheticPointerInput(dev, down, 1u))
                        {
                            return false;
                        }
                        Thread.Sleep(20);

                        NativeMethods.POINTER_TYPE_INFO[] up = new NativeMethods.POINTER_TYPE_INFO[1];
                        up[0].type = NativeMethods.PT_TOUCH;
                        up[0].touchInfo.pointerInfo.pointerType = NativeMethods.PT_TOUCH;
                        up[0].touchInfo.pointerInfo.pointerId = 1u;
                        up[0].touchInfo.pointerInfo.pointerFlags = NativeMethods.POINTER_FLAG_UP;
                        up[0].touchInfo.pointerInfo.ptPixelLocation.X = screenX;
                        up[0].touchInfo.pointerInfo.ptPixelLocation.Y = screenY;

                        if (!NativeMethods.InjectSyntheticPointerInput(dev, up, 1u))
                        {
                            return false;
                        }
                        if (t + 1 < taps)
                        {
                            Thread.Sleep(45);
                        }
                    }

                    Thread.Sleep(25);
                    IntPtr fgAfterTouch = NativeMethods.GetForegroundWindow();
                    focusChanged = (fgBefore != IntPtr.Zero && fgAfterTouch != fgBefore);
                    EmitGhostCursorPulse(targetWindowHwnd, screenX, screenY, 5);
                    methodUsed = isDouble ? "SyntheticPointer_Touch_Double" : "SyntheticPointer_Touch";
                    return true;
                }
            }
            catch
            {
                return false;
            }
        }

        private IntPtr ResolveChildWindowAtScreenPoint(IntPtr targetHwnd, int sx, int sy, long winArea)
        {
            IntPtr bestChild = targetHwnd;
            long bestArea = winArea;

            NativeMethods.EnumChildWindows(targetHwnd, delegate(IntPtr child, IntPtr lParamEnum)
            {
                if (!NativeMethods.IsWindowVisible(child)) return true;
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(child, out rc)) return true;
                int cw = rc.Right - rc.Left;
                int ch = rc.Bottom - rc.Top;
                if (cw <= 0 || ch <= 0) return true;
                if (sx >= rc.Left && sx < rc.Right && sy >= rc.Top && sy < rc.Bottom)
                {
                    long area = (long)cw * (long)ch;
                    if (area <= bestArea)
                    {
                        bestArea = area;
                        bestChild = child;
                    }
                }
                return true;
            }, IntPtr.Zero);

            NativeMethods.POINT ptParentClient = new NativeMethods.POINT();
            ptParentClient.X = sx;
            ptParentClient.Y = sy;
            if (NativeMethods.ScreenToClient(bestChild, ref ptParentClient))
            {
                uint cwpFlags = NativeMethods.CWP_SKIPINVISIBLE | NativeMethods.CWP_SKIPDISABLED | NativeMethods.CWP_SKIPTRANSPARENT;
                IntPtr subChild = NativeMethods.ChildWindowFromPointEx(bestChild, ptParentClient, cwpFlags);
                if (subChild != IntPtr.Zero && subChild != bestChild && NativeMethods.IsWindowVisible(subChild))
                {
                    NativeMethods.RECT subRc;
                    if (NativeMethods.GetWindowRect(subChild, out subRc))
                    {
                        int sw = subRc.Right - subRc.Left;
                        int sh = subRc.Bottom - subRc.Top;
                        if (sw > 0 && sh > 0 && ((long)sw * (long)sh) <= bestArea)
                        {
                            bestChild = subChild;
                        }
                    }
                }
            }
            return bestChild;
        }

        private sealed class HeldKeyEntry
        {
            public ushort Vk;
            public bool IsExtended;
        }

        private readonly object _heldInputLock = new object();
        private readonly List<HeldKeyEntry> _heldPhysicalKeys = new List<HeldKeyEntry>();
        private readonly List<string> _heldPhysicalButtons = new List<string>();

        private static string NormalizeMouseButtonName(string rawButton)
        {
            string b = (rawButton ?? "left").Trim().ToLowerInvariant();
            if (b == "right" || b == "r" || b == "right_click") return "right";
            if (b == "middle" || b == "m" || b == "middle_click") return "middle";
            if (b == "double" || b == "dbl" || b == "double_click") return "double";
            return "left";
        }

        private static void SendPhysicalKeyState(ushort vk, bool isExtended, bool isDown)
        {
            ushort scan = (ushort)(NativeMethods.MapVirtualKeyW((uint)vk, NativeMethods.MAPVK_VK_TO_VSC) & 0xFFFF);
            uint flags = isExtended ? NativeMethods.KEYEVENTF_EXTENDEDKEY : 0u;
            if (!isDown)
            {
                flags |= NativeMethods.KEYEVENTF_KEYUP;
            }
            NativeMethods.INPUT[] inputs = new NativeMethods.INPUT[1];
            inputs[0].type = NativeMethods.INPUT_KEYBOARD;
            inputs[0].U.ki.wVk = vk;
            inputs[0].U.ki.wScan = scan;
            inputs[0].U.ki.dwFlags = flags;
            inputs[0].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            NativeMethods.SendInput(1, inputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
        }

        private static bool ModifiersEquivalent(ushort a, ushort b)
        {
            if (a == b) return true;
            if ((a == NativeMethods.VK_SHIFT || a == NativeMethods.VK_LSHIFT) &&
                (b == NativeMethods.VK_SHIFT || b == NativeMethods.VK_LSHIFT)) return true;
            if ((a == NativeMethods.VK_CONTROL || a == NativeMethods.VK_LCONTROL) &&
                (b == NativeMethods.VK_CONTROL || b == NativeMethods.VK_LCONTROL)) return true;
            if ((a == NativeMethods.VK_MENU || a == NativeMethods.VK_LMENU) &&
                (b == NativeMethods.VK_MENU || b == NativeMethods.VK_LMENU)) return true;
            return false;
        }

        private bool IsKeyCurrentlyHeld(ushort vk)
        {
            lock (_heldInputLock)
            {
                for (int i = 0; i < _heldPhysicalKeys.Count; i++)
                {
                    if (ModifiersEquivalent(_heldPhysicalKeys[i].Vk, vk))
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        private void PressAndTrackKey(ushort vk, bool isExtended)
        {
            SendPhysicalKeyState(vk, isExtended, true);
            lock (_heldInputLock)
            {
                HeldKeyEntry entry = new HeldKeyEntry();
                entry.Vk = vk;
                entry.IsExtended = isExtended;
                _heldPhysicalKeys.Add(entry);
            }
        }

        private void ReleaseAndUntrackKey(ushort vk)
        {
            bool isExt = false;
            lock (_heldInputLock)
            {
                for (int i = _heldPhysicalKeys.Count - 1; i >= 0; i--)
                {
                    if (ModifiersEquivalent(_heldPhysicalKeys[i].Vk, vk))
                    {
                        isExt = _heldPhysicalKeys[i].IsExtended;
                        vk = _heldPhysicalKeys[i].Vk;
                        _heldPhysicalKeys.RemoveAt(i);
                        break;
                    }
                }
            }
            SendPhysicalKeyState(vk, isExt, false);
        }

        private static uint MouseButtonToFlag(string button, bool isDown)
        {
            string b = NormalizeMouseButtonName(button);
            if (b == "right") return isDown ? NativeMethods.MOUSEEVENTF_RIGHTDOWN : NativeMethods.MOUSEEVENTF_RIGHTUP;
            if (b == "middle") return isDown ? NativeMethods.MOUSEEVENTF_MIDDLEDOWN : NativeMethods.MOUSEEVENTF_MIDDLEUP;
            return isDown ? NativeMethods.MOUSEEVENTF_LEFTDOWN : NativeMethods.MOUSEEVENTF_LEFTUP;
        }

        private void PressAndTrackMouseButton(string button)
        {
            string norm = NormalizeMouseButtonName(button);
            if (norm == "double") norm = "left";
            NativeMethods.INPUT[] inputs = new NativeMethods.INPUT[1];
            inputs[0].type = NativeMethods.INPUT_MOUSE;
            inputs[0].U.mi.dwFlags = MouseButtonToFlag(norm, true);
            inputs[0].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            NativeMethods.SendInput(1, inputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
            lock (_heldInputLock)
            {
                _heldPhysicalButtons.Add(norm);
            }
        }

        private void ReleaseAndUntrackMouseButton(string button)
        {
            string norm = NormalizeMouseButtonName(button);
            if (norm == "double") norm = "left";
            lock (_heldInputLock)
            {
                for (int i = _heldPhysicalButtons.Count - 1; i >= 0; i--)
                {
                    if (_heldPhysicalButtons[i] == norm)
                    {
                        _heldPhysicalButtons.RemoveAt(i);
                        break;
                    }
                }
            }
            NativeMethods.INPUT[] inputs = new NativeMethods.INPUT[1];
            inputs[0].type = NativeMethods.INPUT_MOUSE;
            inputs[0].U.mi.dwFlags = MouseButtonToFlag(norm, false);
            inputs[0].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            NativeMethods.SendInput(1, inputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
        }

        private bool HasAnyHeldPhysicalInput()
        {
            lock (_heldInputLock)
            {
                return _heldPhysicalKeys.Count > 0 || _heldPhysicalButtons.Count > 0;
            }
        }

        private void ReleaseAllHeldPhysicalInputs()
        {
            List<string> btnsToRelease;
            List<HeldKeyEntry> keysToRelease;
            lock (_heldInputLock)
            {
                btnsToRelease = new List<string>(_heldPhysicalButtons);
                _heldPhysicalButtons.Clear();
                keysToRelease = new List<HeldKeyEntry>(_heldPhysicalKeys);
                _heldPhysicalKeys.Clear();
            }

            for (int i = btnsToRelease.Count - 1; i >= 0; i--)
            {
                try
                {
                    NativeMethods.INPUT[] inputs = new NativeMethods.INPUT[1];
                    inputs[0].type = NativeMethods.INPUT_MOUSE;
                    inputs[0].U.mi.dwFlags = MouseButtonToFlag(btnsToRelease[i], false);
                    inputs[0].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                    NativeMethods.SendInput(1, inputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
                }
                catch
                {
                }
            }

            for (int i = keysToRelease.Count - 1; i >= 0; i--)
            {
                try
                {
                    SendPhysicalKeyState(keysToRelease[i].Vk, keysToRelease[i].IsExtended, false);
                }
                catch
                {
                }
            }
        }

        private static void ClampToVirtualDesktop(int screenX, int screenY, out int clampedX, out int clampedY)
        {
            int vx = NativeMethods.GetSystemMetrics(NativeMethods.SM_XVIRTUALSCREEN);
            int vy = NativeMethods.GetSystemMetrics(NativeMethods.SM_YVIRTUALSCREEN);
            int vw = NativeMethods.GetSystemMetrics(NativeMethods.SM_CXVIRTUALSCREEN);
            int vh = NativeMethods.GetSystemMetrics(NativeMethods.SM_CYVIRTUALSCREEN);
            if (vw <= 0) vw = 1;
            if (vh <= 0) vh = 1;

            int maxX = vx + vw - 1;
            int maxY = vy + vh - 1;
            clampedX = screenX < vx ? vx : (screenX > maxX ? maxX : screenX);
            clampedY = screenY < vy ? vy : (screenY > maxY ? maxY : screenY);
        }

        private static void NormalizeVirtualDesktopPoint(
            int screenX,
            int screenY,
            out int clampedX,
            out int clampedY,
            out int normX,
            out int normY)
        {
            int vx = NativeMethods.GetSystemMetrics(NativeMethods.SM_XVIRTUALSCREEN);
            int vy = NativeMethods.GetSystemMetrics(NativeMethods.SM_YVIRTUALSCREEN);
            int vw = NativeMethods.GetSystemMetrics(NativeMethods.SM_CXVIRTUALSCREEN);
            int vh = NativeMethods.GetSystemMetrics(NativeMethods.SM_CYVIRTUALSCREEN);
            if (vw <= 0) vw = 1;
            if (vh <= 0) vh = 1;

            int maxX = vx + vw - 1;
            int maxY = vy + vh - 1;
            clampedX = screenX < vx ? vx : (screenX > maxX ? maxX : screenX);
            clampedY = screenY < vy ? vy : (screenY > maxY ? maxY : screenY);

            int nx = (int)(((long)(clampedX - vx) * 65536L + 32768L) / vw);
            int ny = (int)(((long)(clampedY - vy) * 65536L + 32768L) / vh);
            if (nx < 0) nx = 0; else if (nx > 65535) nx = 65535;
            if (ny < 0) ny = 0; else if (ny > 65535) ny = 65535;
            normX = nx;
            normY = ny;
        }

        private static void SendPhysicalMouseMove(int screenX, int screenY)
        {
            int clampedX;
            int clampedY;
            int nx;
            int ny;
            NormalizeVirtualDesktopPoint(screenX, screenY, out clampedX, out clampedY, out nx, out ny);

            NativeMethods.INPUT[] mv = new NativeMethods.INPUT[1];
            mv[0].type = NativeMethods.INPUT_MOUSE;
            mv[0].U.mi.dx = nx;
            mv[0].U.mi.dy = ny;
            mv[0].U.mi.dwFlags = NativeMethods.MOUSEEVENTF_MOVE | NativeMethods.MOUSEEVENTF_ABSOLUTE | NativeMethods.MOUSEEVENTF_VIRTUALDESK;
            mv[0].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
            NativeMethods.SendInput(1, mv, Marshal.SizeOf(typeof(NativeMethods.INPUT)));

            NativeMethods.POINT actualPt;
            if (NativeMethods.GetCursorPos(out actualPt) &&
                (Math.Abs(actualPt.X - clampedX) > 2 || Math.Abs(actualPt.Y - clampedY) > 2))
            {
                NativeMethods.SendInput(1, mv, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
                if (NativeMethods.GetCursorPos(out actualPt) &&
                    (Math.Abs(actualPt.X - clampedX) > 2 || Math.Abs(actualPt.Y - clampedY) > 2))
                {
                    NativeMethods.SetCursorPos(clampedX, clampedY);
                }
            }
        }

        private static bool TryResolveAnyKeyToken(string rawToken, out ushort vk, out bool isExtended)
        {
            vk = 0;
            isExtended = false;
            if (string.IsNullOrEmpty(rawToken))
            {
                return false;
            }
            if (TryResolveSpecialKeyToken(rawToken, out vk, out isExtended))
            {
                return true;
            }

            string t = rawToken.Trim();
            if (t.Length >= 2 && t[0] == '{' && t[t.Length - 1] == '}')
            {
                t = t.Substring(1, t.Length - 2).Trim();
            }
            if (t.Length == 0) return false;
            string up = t.ToUpperInvariant();

            switch (up)
            {
                case "SHIFT":
                case "LSHIFT":
                    vk = NativeMethods.VK_LSHIFT; isExtended = false; return true;
                case "RSHIFT":
                    vk = NativeMethods.VK_RSHIFT; isExtended = true; return true;
                case "CTRL":
                case "CTL":
                case "CONTROL":
                case "LCTRL":
                case "LCONTROL":
                    vk = NativeMethods.VK_LCONTROL; isExtended = false; return true;
                case "RCTRL":
                case "RCONTROL":
                    vk = NativeMethods.VK_RCONTROL; isExtended = true; return true;
                case "ALT":
                case "MENU":
                case "OPTION":
                case "OPT":
                case "LALT":
                case "LMENU":
                    vk = NativeMethods.VK_LMENU; isExtended = false; return true;
                case "RALT":
                case "RMENU":
                case "ALTGR":
                    vk = NativeMethods.VK_RMENU; isExtended = true; return true;
                case "WIN":
                case "WINDOWS":
                case "WINKEY":
                case "LWIN":
                case "META":
                case "CMD":
                case "COMMAND":
                case "SUPER":
                    vk = NativeMethods.VK_LWIN; isExtended = true; return true;
                case "RWIN":
                    vk = NativeMethods.VK_RWIN; isExtended = true; return true;
                case "INSERT":
                case "INS":
                    vk = NativeMethods.VK_INSERT; isExtended = true; return true;
                case "PRINTSCREEN":
                case "PRTSC":
                case "SNAPSHOT":
                    vk = NativeMethods.VK_SNAPSHOT; isExtended = true; return true;
                case "APPS":
                case "CONTEXTMENU":
                    vk = NativeMethods.VK_APPS; isExtended = true; return true;
                case "CAPSLOCK":
                case "CAPS":
                    vk = NativeMethods.VK_CAPITAL; isExtended = false; return true;
                case "PLUS":
                case "OEM_PLUS":
                    vk = 0xBB; isExtended = false; return true;
                case "MINUS":
                case "OEM_MINUS":
                    vk = 0xBD; isExtended = false; return true;
                case "ADD":
                    vk = 0x6B; isExtended = false; return true;
                case "SUBTRACT":
                    vk = 0x6D; isExtended = false; return true;
                case "MULTIPLY":
                    vk = 0x6A; isExtended = false; return true;
                case "DIVIDE":
                    vk = 0x6F; isExtended = true; return true;
                case "COMMA":
                    vk = 0xBC; isExtended = false; return true;
                case "PERIOD":
                case "DOT":
                    vk = 0xBE; isExtended = false; return true;
                case "TILDE":
                case "GRAVE":
                    vk = 0xC0; isExtended = false; return true;
                case "SLASH":
                    vk = 0xBF; isExtended = false; return true;
                case "BACKSLASH":
                    vk = 0xDC; isExtended = false; return true;
                case "LBRACKET":
                    vk = 0xDB; isExtended = false; return true;
                case "RBRACKET":
                    vk = 0xDD; isExtended = false; return true;
                case "SEMICOLON":
                    vk = 0xBA; isExtended = false; return true;
                case "QUOTE":
                    vk = 0xDE; isExtended = false; return true;
            }

            if (up.Length >= 2 && up[0] == 'F')
            {
                int fNum;
                if (int.TryParse(up.Substring(1), NumberStyles.Integer, CultureInfo.InvariantCulture, out fNum) &&
                    fNum >= 1 && fNum <= 24)
                {
                    vk = (ushort)(NativeMethods.VK_F1 + (fNum - 1));
                    isExtended = false;
                    return true;
                }
            }

            if (t.Length == 1)
            {
                char ch = t[0];
                if (ch >= 'a' && ch <= 'z')
                {
                    vk = (ushort)(ch - 'a' + 'A');
                    isExtended = false;
                    return true;
                }
                if ((ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9'))
                {
                    vk = (ushort)ch;
                    isExtended = false;
                    return true;
                }
                short vkScan = NativeMethods.VkKeyScanW(ch);
                if (vkScan != -1)
                {
                    ushort resolved = (ushort)(vkScan & 0xFF);
                    if (resolved != 0)
                    {
                        vk = resolved;
                        isExtended = false;
                        return true;
                    }
                }
            }

            return false;
        }

        private static string CanonicalizeKeyInputExpression(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string s = raw.Trim();
            if (s.Length == 0) return "";

            // 1. Standalone SendKeys brace tokens: {ENTER} -> Enter, {TAB} -> Tab, {ESC} -> Esc, {BS}/{BKSP} -> Backspace, {DEL} -> Delete
            if (s.Length >= 3 && s[0] == '{' && s[s.Length - 1] == '}' && s.IndexOf('}', 1) == s.Length - 1)
            {
                string inner = s.Substring(1, s.Length - 2).Trim();
                if (inner.Length > 0)
                {
                    return CanonicalizeSingleKeyAlias(inner);
                }
            }

            // 2. SendKeys modifier prefixes: ^s -> Ctrl+s, ^+s -> Ctrl+Shift+s, %{F4} -> Alt+F4, ^+{TAB} -> Ctrl+Shift+Tab
            if (s.Length >= 2 && (s[0] == '^' || s[0] == '%' || s[0] == '+'))
            {
                int idx = 0;
                List<string> sendMods = new List<string>(3);
                while (idx < s.Length && idx < 3)
                {
                    char mc = s[idx];
                    if (mc == '^') { sendMods.Add("Ctrl"); idx++; }
                    else if (mc == '%') { sendMods.Add("Alt"); idx++; }
                    else if (mc == '+') { sendMods.Add("Shift"); idx++; }
                    else { break; }
                }
                if (sendMods.Count > 0 && idx < s.Length)
                {
                    string tail = s.Substring(idx).Trim();
                    bool tailIsBrace = tail.Length >= 3 && tail[0] == '{' && tail[tail.Length - 1] == '}' && tail.IndexOf('}', 1) == tail.Length - 1;
                    bool tailIsSingleAlnum = tail.Length == 1 && ((tail[0] >= 'a' && tail[0] <= 'z') || (tail[0] >= 'A' && tail[0] <= 'Z') || (tail[0] >= '0' && tail[0] <= '9'));
                    if (tailIsBrace)
                    {
                        string inner = CanonicalizeSingleKeyAlias(tail.Substring(1, tail.Length - 2).Trim());
                        return string.Join("+", sendMods.ToArray()) + "+" + inner;
                    }
                    if (tailIsSingleAlnum && !(sendMods.Count == 1 && sendMods[0] == "Shift" && char.IsDigit(tail[0])))
                    {
                        return string.Join("+", sendMods.ToArray()) + "+" + tail;
                    }
                }
            }

            // 3. Spaces around '+': "Ctrl + Shift + S" -> "Ctrl+Shift+S" (preserving trailing "++")
            if (s.IndexOf('+') >= 0)
            {
                bool trailingPlus = s.EndsWith("++", StringComparison.Ordinal) || Regex.IsMatch(s, "\\+\\s+\\+$");
                string body = trailingPlus ? Regex.Replace(s, "\\s*\\+$", "") : s;
                string[] rawParts = body.Split('+');
                List<string> cleanParts = new List<string>(rawParts.Length + 1);
                bool allNonEmpty = true;
                for (int i = 0; i < rawParts.Length; i++)
                {
                    string part = rawParts[i].Trim();
                    if (part.Length == 0)
                    {
                        allNonEmpty = false;
                        break;
                    }
                    cleanParts.Add(CanonicalizeSingleKeyAlias(part));
                }
                if (allNonEmpty && cleanParts.Count >= 1)
                {
                    if (trailingPlus)
                    {
                        return string.Join("+", cleanParts.ToArray()) + "++";
                    }
                    if (cleanParts.Count >= 2)
                    {
                        return string.Join("+", cleanParts.ToArray());
                    }
                }
            }

            return CanonicalizeSingleKeyAlias(s);
        }

        private static string CanonicalizeSingleKeyAlias(string rawPart)
        {
            if (string.IsNullOrEmpty(rawPart)) return "";
            string p = rawPart.Trim();
            if (p.Length >= 3 && p[0] == '{' && p[p.Length - 1] == '}' && p.IndexOf('}', 1) == p.Length - 1)
            {
                p = p.Substring(1, p.Length - 2).Trim();
            }
            string up = p.ToUpperInvariant();
            switch (up)
            {
                case "RETURN":
                case "CR":
                    return "Enter";
                case "ESCAPE":
                    return "Esc";
                case "DEL":
                    return "Delete";
                case "BKSP":
                case "BACK":
                case "BS":
                    return "Backspace";
                case "SPACEBAR":
                    return "Space";
                case "CTL":
                    return "Ctrl";
                case "SUPER":
                case "META":
                case "COMMAND":
                case "CMD":
                case "WINDOWS":
                case "WINKEY":
                    return "Win";
                case "OPTION":
                case "OPT":
                    return "Alt";
                case "PGUP":
                case "PAGE_UP":
                    return "PageUp";
                case "PGDN":
                case "PAGE_DOWN":
                    return "PageDown";
                case "INS":
                    return "Insert";
                default:
                    return p;
            }
        }

        private static bool TryParseKeyChord(string rawExpr, out List<HeldKeyEntry> chordKeys)
        {
            chordKeys = new List<HeldKeyEntry>();
            if (string.IsNullOrWhiteSpace(rawExpr)) return false;
            string expr = CanonicalizeKeyInputExpression(rawExpr);
            if (expr.Length >= 2 && expr[0] == '{' && expr[expr.Length - 1] == '}')
            {
                expr = expr.Substring(1, expr.Length - 2).Trim();
            }
            if (expr.Length <= 1 || expr.IndexOf('+') < 0)
            {
                return false;
            }

            bool trailingPlus = expr.EndsWith("++", StringComparison.Ordinal);
            if (trailingPlus)
            {
                expr = expr.Substring(0, expr.Length - 1);
            }

            string[] rawParts = expr.Split('+');
            List<string> parts = new List<string>();
            for (int i = 0; i < rawParts.Length; i++)
            {
                string part = rawParts[i].Trim();
                if (part.Length == 0)
                {
                    if (trailingPlus && i == rawParts.Length - 1)
                    {
                        parts.Add("+");
                        continue;
                    }
                    return false;
                }
                parts.Add(part);
            }
            if (parts.Count < 2) return false;

            for (int i = 0; i < parts.Count; i++)
            {
                ushort vk;
                bool ext;
                if (!TryResolveAnyKeyToken(parts[i], out vk, out ext))
                {
                    chordKeys.Clear();
                    return false;
                }
                HeldKeyEntry hk = new HeldKeyEntry();
                hk.Vk = vk;
                hk.IsExtended = ext;
                chordKeys.Add(hk);
            }
            return chordKeys.Count >= 2;
        }

        private static bool HasModifiersParam(Dictionary<string, object> p)
        {
            if (p == null || !p.ContainsKey("modifiers") || p["modifiers"] == null) return false;
            object raw = p["modifiers"];
            if (raw is string) return !string.IsNullOrWhiteSpace((string)raw);
            ArrayList al = AsArrayList(raw);
            return al != null && al.Count > 0;
        }

        private static bool TryParseModifiersParam(Dictionary<string, object> p, out List<HeldKeyEntry> mods, out List<string> labels)
        {
            mods = new List<HeldKeyEntry>();
            labels = new List<string>();
            if (p == null || !p.ContainsKey("modifiers") || p["modifiers"] == null)
            {
                return false;
            }

            List<string> rawTokens = new List<string>();
            object raw = p["modifiers"];
            if (raw is string)
            {
                string s = ((string)raw).Trim();
                string[] split = s.Split(new char[] { '+', ',', ' ' }, StringSplitOptions.RemoveEmptyEntries);
                for (int i = 0; i < split.Length; i++) rawTokens.Add(split[i]);
            }
            else
            {
                ArrayList al = AsArrayList(raw);
                if (al != null)
                {
                    for (int i = 0; i < al.Count; i++)
                    {
                        if (al[i] != null)
                        {
                            string tok = al[i].ToString().Trim();
                            if (tok.Length > 0) rawTokens.Add(tok);
                        }
                    }
                }
            }

            for (int i = 0; i < rawTokens.Count; i++)
            {
                ushort vk;
                bool ext;
                if (!TryResolveAnyKeyToken(rawTokens[i], out vk, out ext))
                {
                    throw new ArgumentException("Unknown modifier key token: '" + rawTokens[i] + "'.");
                }
                HeldKeyEntry entry = new HeldKeyEntry();
                entry.Vk = vk;
                entry.IsExtended = ext;
                mods.Add(entry);
                labels.Add(rawTokens[i]);
            }
            return mods.Count > 0;
        }

        private void PressStepModifiers(List<HeldKeyEntry> mods, out List<HeldKeyEntry> newlyPressed)
        {
            newlyPressed = new List<HeldKeyEntry>();
            if (mods == null || mods.Count == 0) return;
            for (int i = 0; i < mods.Count; i++)
            {
                HeldKeyEntry m = mods[i];
                if (!IsKeyCurrentlyHeld(m.Vk))
                {
                    PressAndTrackKey(m.Vk, m.IsExtended);
                    newlyPressed.Add(m);
                }
            }
        }

        private void ReleaseStepModifiers(List<HeldKeyEntry> newlyPressed)
        {
            if (newlyPressed == null || newlyPressed.Count == 0) return;
            for (int i = newlyPressed.Count - 1; i >= 0; i--)
            {
                ReleaseAndUntrackKey(newlyPressed[i].Vk);
            }
        }

        private static List<NativeMethods.POINT> ParsePointsList(Dictionary<string, object> p, NativeMethods.RECT winRect, bool isScreen)
        {
            List<NativeMethods.POINT> pts = new List<NativeMethods.POINT>();
            if (p == null || !p.ContainsKey("points") || p["points"] == null) return pts;
            ArrayList rawPts = AsArrayList(p["points"]);
            if (rawPts == null || rawPts.Count == 0) return pts;

            for (int i = 0; i < rawPts.Count; i++)
            {
                object item = rawPts[i];
                if (item == null) continue;
                int px = 0;
                int py = 0;
                bool parsed = false;
                Dictionary<string, object> dict = AsStringDict(item);
                if (dict != null && dict.ContainsKey("x") && dict.ContainsKey("y") && dict["x"] != null && dict["y"] != null)
                {
                    px = GetIntParam(dict, "x", 0);
                    py = GetIntParam(dict, "y", 0);
                    parsed = true;
                }
                else
                {
                    ArrayList pair = AsArrayList(item);
                    if (pair != null && pair.Count >= 2 && pair[0] != null && pair[1] != null)
                    {
                        int.TryParse(pair[0].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out px);
                        int.TryParse(pair[1].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out py);
                        parsed = true;
                    }
                }
                if (parsed)
                {
                    NativeMethods.POINT pt = new NativeMethods.POINT();
                    pt.X = isScreen ? px : (winRect.Left + px);
                    pt.Y = isScreen ? py : (winRect.Top + py);
                    pts.Add(pt);
                }
            }
            return pts;
        }

        private static void SleepShortMs(int ms)
        {
            if (ms <= 0)
            {
                return;
            }

            // Su Windows 11 (22000+), i processi headless/background possono subire
            // Timer Resolution Coalescing (PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION)
            // che ignora timeBeginPeriod(1) e quantizza Thread.Sleep(1..15) a ~15.6 ms.
            // Per attese > 20 ms dorme la parte grossa lasciando 18 ms di margine, poi rifinisce
            // con Stopwatch + Thread.Sleep(0)/SpinWait (cede la CPU al target senza attendere il tick).
            long freq = Stopwatch.Frequency;
            long targetTicks = Stopwatch.GetTimestamp() + (long)((double)ms * (double)freq / 1000.0);

            if (ms > 20)
            {
                int coarseMs = ms - 18;
                if (coarseMs > 0)
                {
                    Thread.Sleep(coarseMs);
                }
            }

            long yieldThresholdTicks = freq / 2000L; // 0.5 ms
            while (true)
            {
                long remainingTicks = targetTicks - Stopwatch.GetTimestamp();
                if (remainingTicks <= 0)
                {
                    break;
                }
                if (remainingTicks > yieldThresholdTicks)
                {
                    Thread.Sleep(0);
                }
                else
                {
                    Thread.SpinWait(32);
                }
            }
        }

        private bool ExecuteDragAndDrop(
            IntPtr targetHwnd,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            out string methodUsed,
            out string reasonUsed,
            Dictionary<string, object> extraData)
        {
            methodUsed = "None";
            reasonUsed = "";
            NativeMethods.RECT winRect;
            NativeMethods.GetWindowRect(targetHwnd, out winRect);
            int winW = Math.Max(1, winRect.Right - winRect.Left);
            int winH = Math.Max(1, winRect.Bottom - winRect.Top);
            long winArea = (long)winW * (long)winH;

            bool hasExplicitIsScreen = p != null && p.ContainsKey("is_screen_coords") && p["is_screen_coords"] != null;
            bool isScreen = GetBoolParam(p, "is_screen_coords", false);
            bool autoDetectedScreen = false;
            int steps = Math.Max(2, Math.Min(100, GetIntParam(p, "steps", 10)));
            string button = NormalizeMouseButtonName(GetStringParam(p, "button", "left"));
            if (button == "double") button = "left";

            List<HeldKeyEntry> modSpecs;
            List<string> modLabels;
            bool hasModifiers = TryParseModifiersParam(p, out modSpecs, out modLabels);

            List<NativeMethods.POINT> screenPts = ResolveSpatialPointsList(p, winRect, hasExplicitIsScreen, ref isScreen, out autoDetectedScreen);
            bool hasMultiPoints = screenPts.Count >= 2;
            int fromX;
            int fromY;
            int toX;
            int toY;

            if (hasMultiPoints)
            {
                fromX = isScreen ? screenPts[0].X : (screenPts[0].X - winRect.Left);
                fromY = isScreen ? screenPts[0].Y : (screenPts[0].Y - winRect.Top);
                NativeMethods.POINT lastPt = screenPts[screenPts.Count - 1];
                toX = isScreen ? lastPt.X : (lastPt.X - winRect.Left);
                toY = isScreen ? lastPt.Y : (lastPt.Y - winRect.Top);
            }
            else
            {
                int srcScreenX, srcScreenY, srcWinX, srcWinY;
                bool srcIsScr, srcAuto;
                TryResolveSpatialPoint(
                    p,
                    targetHwnd,
                    new string[] { "x", "from_x", "start_x" },
                    new string[] { "y", "from_y", "start_y" },
                    new string[] { "from_anchor", "anchor", "position" },
                    false,
                    true,
                    winW / 3,
                    winH / 2,
                    out srcScreenX,
                    out srcScreenY,
                    out srcWinX,
                    out srcWinY,
                    out srcIsScr,
                    out srcAuto);

                int dstScreenX, dstScreenY, dstWinX, dstWinY;
                bool dstIsScr, dstAuto;
                TryResolveSpatialPoint(
                    p,
                    targetHwnd,
                    new string[] { "to_x", "x2", "end_x" },
                    new string[] { "to_y", "y2", "end_y" },
                    new string[] { "to_anchor" },
                    false,
                    true,
                    (winW * 2) / 3,
                    winH / 2,
                    out dstScreenX,
                    out dstScreenY,
                    out dstWinX,
                    out dstWinY,
                    out dstIsScr,
                    out dstAuto);

                if (srcAuto || dstAuto)
                {
                    autoDetectedScreen = true;
                    isScreen = true;
                }

                fromX = srcIsScr ? srcScreenX : srcWinX;
                fromY = srcIsScr ? srcScreenY : srcWinY;
                toX = dstIsScr ? dstScreenX : dstWinX;
                toY = dstIsScr ? dstScreenY : dstWinY;

                NativeMethods.POINT p0 = new NativeMethods.POINT();
                p0.X = srcScreenX;
                p0.Y = srcScreenY;
                NativeMethods.POINT p1 = new NativeMethods.POINT();
                p1.X = dstScreenX;
                p1.Y = dstScreenY;
                screenPts.Add(p0);
                screenPts.Add(p1);
            }

            int screenX1 = screenPts[0].X;
            int screenY1 = screenPts[0].Y;
            IntPtr hitChildHwnd = ResolveChildWindowAtScreenPoint(targetHwnd, screenX1, screenY1, winArea);

            bool allowFgDrag = GetBoolParam(p, "allow_foreground_fallback", GetBoolParam(p, "allow_physical_fallback", false));
            bool forceFgDrag = GetBoolParam(p, "force_foreground_fallback", false);
            bool usePhysicalDrag = GetBoolParam(p, "atomic_physical", false) ||
                                   _physicalScopeDepth > 0 ||
                                   GetBoolParam(p, "use_physical_drag", false) ||
                                   forceFgDrag ||
                                   hasModifiers ||
                                   button != "left" ||
                                   HasAnyHeldPhysicalInput() ||
                                   (allowFgDrag && IsLikelyNonPostMessageWindow(hitChildHwnd));

            if (usePhysicalDrag)
            {
                int physSteps;
                if (p != null && p.ContainsKey("steps") && p["steps"] != null)
                {
                    physSteps = Math.Max(2, Math.Min(100, GetIntParam(p, "steps", 10)));
                }
                else
                {
                    int x1 = screenPts[0].X;
                    int y1 = screenPts[0].Y;
                    int x2 = screenPts[screenPts.Count - 1].X;
                    int y2 = screenPts[screenPts.Count - 1].Y;
                    int distPx = (int)Math.Sqrt((double)(x2 - x1) * (x2 - x1) + (double)(y2 - y1) * (y2 - y1));
                    physSteps = Math.Max(5, Math.Min(16, distPx / 45));
                }
                steps = physSteps;
                int stepDelayMs = Math.Max(0, Math.Min(100, GetIntParam(p, "step_delay_ms", 3)));
                int prePressSettleMs = Math.Max(0, Math.Min(500, GetIntParam(p, "pre_press_delay_ms", 4)));
                int pressDelayMs = Math.Max(0, Math.Min(1000, GetIntParam(p, "press_delay_ms", 6)));
                int preReleaseSettleMs = Math.Max(0, Math.Min(500, GetIntParam(p, "pre_release_delay_ms", 5)));
                int postReleaseSettleMs = Math.Max(0, Math.Min(500, GetIntParam(p, "post_release_delay_ms", 4)));
                PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(targetHwnd, p);
                reasonUsed = GetStringParam(p, "reason", hasModifiers ? "MODIFIER_MOUSE_COMBO" : "UIA_PATTERN_UNAVAILABLE");
                if (before != null)
                {
                    before.FocusStolenForced = true;
                    before.Reason = reasonUsed;
                }
                if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
                {
                    if (before != null) before.FocusStolenForced = false;
                    return false;
                }

                bool guardFailed = false;
                bool aborted = false;
                string fgActualDiag = "";
                string winAtPointDiag = "";
                string dismissedPopupHwnd = null;
                IDisposable lockScope = null;
                bool ownsScope = (_physicalScopeDepth == 0);
                if (ownsScope)
                {
                    lockScope = InputLockGuard.EnterScope(4500);
                }
                else
                {
                    TrackPhysicalTargetWindow(_outerPhysicalSnapshot, targetHwnd, physSnap.WasIconic);
                    HeartbeatPhysicalScope(4500);
                }
                _physicalScopeDepth++;
                List<HeldKeyEntry> pressedMods = null;
                bool buttonPressed = false;
                try
                {
                    ClampToVirtualDesktop(screenX1, screenY1, out screenX1, out screenY1);
                    if (screenPts.Count > 0)
                    {
                        NativeMethods.POINT clampedP0 = screenPts[0];
                        clampedP0.X = screenX1;
                        clampedP0.Y = screenY1;
                        screenPts[0] = clampedP0;
                    }
                    AcquireForegroundReliable(targetHwnd);
                    EnsureWindowVisibleAtPoint(targetHwnd, screenX1, screenY1);
                    if (!VerifyPreSendInputGuard(targetHwnd, true, screenX1, screenY1, out fgActualDiag, out winAtPointDiag))
                    {
                        guardFailed = true;
                    }
                    else
                    {
                        DismissSamePidLightDismissPopupsIfNeeded(targetHwnd, p, out dismissedPopupHwnd);
                        NativeMethods.timeBeginPeriod(1);
                        try
                        {
                            PressStepModifiers(modSpecs, out pressedMods);
                            if (pressedMods != null && pressedMods.Count > 0 && prePressSettleMs > 0)
                            {
                                SleepShortMs(prePressSettleMs);
                            }
                            SendPhysicalMouseMove(screenX1, screenY1);
                            if (prePressSettleMs > 0)
                            {
                                SleepShortMs(prePressSettleMs);
                            }
                            PressAndTrackMouseButton(button);
                            buttonPressed = true;
                            if (pressDelayMs > 0)
                            {
                                SleepShortMs(pressDelayMs);
                            }

                            long lastBeatTicks = DateTime.UtcNow.Ticks;
                            for (int seg = 0; seg < screenPts.Count - 1 && !aborted; seg++)
                            {
                                int segX1 = screenPts[seg].X;
                                int segY1 = screenPts[seg].Y;
                                int segX2 = screenPts[seg + 1].X;
                                int segY2 = screenPts[seg + 1].Y;
                                for (int s = 1; s <= physSteps; s++)
                                {
                                    if (IsPanicStopRequested())
                                    {
                                        aborted = true;
                                        break;
                                    }
                                    long nowTicks = DateTime.UtcNow.Ticks;
                                    if (nowTicks - lastBeatTicks >= 500L * TimeSpan.TicksPerMillisecond)
                                    {
                                        HeartbeatPhysicalScope(4500);
                                        lastBeatTicks = nowTicks;
                                    }
                                    int sx = segX1 + ((segX2 - segX1) * s) / physSteps;
                                    int sy = segY1 + ((segY2 - segY1) * s) / physSteps;
                                    SendPhysicalMouseMove(sx, sy);
                                    if (stepDelayMs > 0)
                                    {
                                        SleepShortMs(stepDelayMs);
                                    }
                                }
                            }

                            if (!aborted)
                            {
                                if (preReleaseSettleMs > 0)
                                {
                                    SleepShortMs(preReleaseSettleMs);
                                }
                                if (buttonPressed)
                                {
                                    ReleaseAndUntrackMouseButton(button);
                                    buttonPressed = false;
                                }
                                if (postReleaseSettleMs > 0)
                                {
                                    SleepShortMs(postReleaseSettleMs);
                                }
                                methodUsed = hasModifiers
                                    ? "Physical_SendInput_ModifierDragAndDrop"
                                    : "ForegroundFallback_SendInput_DragAndDrop";
                            }
                        }
                        finally
                        {
                            NativeMethods.timeEndPeriod(1);
                        }
                    }
                }
                finally
                {
                    if (buttonPressed)
                    {
                        try { ReleaseAndUntrackMouseButton(button); } catch { }
                    }
                    if (pressedMods != null && pressedMods.Count > 0)
                    {
                        try { ReleaseStepModifiers(pressedMods); } catch { }
                    }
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

                if (aborted)
                {
                    return false;
                }
                if (guardFailed)
                {
                    methodUsed = "FOREGROUND_OR_HITTEST_FAILED";
                    if (before != null) before.FocusStolenForced = false;
                    if (extraData != null)
                    {
                        extraData["error"] = "FOREGROUND_OR_HITTEST_FAILED";
                        extraData["error_code"] = "FOREGROUND_OR_HITTEST_FAILED";
                        extraData["recovery_hint"] = "Finestra target non in foreground o occlusa al punto indicato: verifica posizione/stato con cu_observe.";
                        extraData["foreground_actual"] = fgActualDiag;
                        extraData["window_at_point"] = winAtPointDiag;
                    }
                    return false;
                }
                if (!string.IsNullOrEmpty(dismissedPopupHwnd) && extraData != null)
                {
                    extraData["dismissed_transient_popup"] = dismissedPopupHwnd;
                }
            }
            else
            {
                int stepDelayMs = Math.Max(0, Math.Min(100, GetIntParam(p, "step_delay_ms", 6)));
                NativeMethods.POINT ptStart = new NativeMethods.POINT();
                ptStart.X = screenPts[0].X;
                ptStart.Y = screenPts[0].Y;
                NativeMethods.ScreenToClient(hitChildHwnd, ref ptStart);

                IntPtr lParamStart = NativeMethods.MakeLParam(ptStart.X, ptStart.Y);
                NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_MOUSEMOVE, IntPtr.Zero, lParamStart);
                NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONDOWN, new IntPtr(NativeMethods.MK_LBUTTON), lParamStart);

                IntPtr lastLParam = lParamStart;
                for (int seg = 0; seg < screenPts.Count - 1; seg++)
                {
                    NativeMethods.POINT ptA = new NativeMethods.POINT();
                    ptA.X = screenPts[seg].X;
                    ptA.Y = screenPts[seg].Y;
                    NativeMethods.ScreenToClient(hitChildHwnd, ref ptA);

                    NativeMethods.POINT ptB = new NativeMethods.POINT();
                    ptB.X = screenPts[seg + 1].X;
                    ptB.Y = screenPts[seg + 1].Y;
                    NativeMethods.ScreenToClient(hitChildHwnd, ref ptB);

                    for (int s = 1; s <= steps; s++)
                    {
                        if (IsPanicStopRequested())
                        {
                            NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lastLParam);
                            return false;
                        }
                        int cx = ptA.X + ((ptB.X - ptA.X) * s) / steps;
                        int cy = ptA.Y + ((ptB.Y - ptA.Y) * s) / steps;
                        lastLParam = NativeMethods.MakeLParam(cx, cy);
                        NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_MOUSEMOVE, new IntPtr(NativeMethods.MK_LBUTTON), lastLParam);
                        if (stepDelayMs > 0)
                        {
                            SleepShortMs(stepDelayMs);
                        }
                    }
                }

                NativeMethods.PostMessage(hitChildHwnd, NativeMethods.WM_LBUTTONUP, IntPtr.Zero, lastLParam);
                methodUsed = "Win32_PostMessage_DragAndDrop";
            }

            extraData["hwnd"] = FormatHwnd(targetHwnd);
            extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
            extraData["from_x"] = fromX;
            extraData["from_y"] = fromY;
            extraData["to_x"] = toX;
            extraData["to_y"] = toY;
            extraData["steps"] = steps;
            if (hasMultiPoints)
            {
                extraData["points_count"] = screenPts.Count;
            }
            if (button != "left")
            {
                extraData["button"] = button;
            }
            if (hasModifiers && modLabels.Count > 0)
            {
                extraData["modifiers"] = modLabels;
            }
            if (autoDetectedScreen)
            {
                extraData["auto_detected_screen_coords"] = true;
            }
            return true;
        }

        private bool TryDispatchPhysicalMouseWheel(
            IntPtr targetHwnd,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            ref int screenX,
            ref int screenY,
            int delta,
            bool isHoriz,
            int repeat,
            bool hasModifiers,
            List<HeldKeyEntry> modSpecs,
            string defaultReason,
            string fallbackMethodName,
            out string methodUsed,
            out string reasonUsed,
            Dictionary<string, object> extraData)
        {
            methodUsed = "None";
            PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(targetHwnd, p);
            reasonUsed = GetStringParam(p, "reason", defaultReason);
            if (before != null)
            {
                before.FocusStolenForced = true;
                before.Reason = reasonUsed;
            }
            if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
            {
                if (before != null) before.FocusStolenForced = false;
                return false;
            }

            bool guardFailed = false;
            bool aborted = false;
            bool wheelDispatched = false;
            string fgActualDiag = "";
            string winAtPointDiag = "";
            IDisposable lockScope = null;
            bool ownsScope = (_physicalScopeDepth == 0);
            if (ownsScope)
            {
                lockScope = InputLockGuard.EnterScope(4500);
            }
            else
            {
                TrackPhysicalTargetWindow(_outerPhysicalSnapshot, targetHwnd, physSnap.WasIconic);
                HeartbeatPhysicalScope(4500);
            }
            _physicalScopeDepth++;
            List<HeldKeyEntry> pressedMods = null;
            try
            {
                ClampToVirtualDesktop(screenX, screenY, out screenX, out screenY);
                AcquireForegroundReliable(targetHwnd);
                EnsureWindowVisibleAtPoint(targetHwnd, screenX, screenY);
                if (!VerifyPreSendInputGuard(targetHwnd, true, screenX, screenY, out fgActualDiag, out winAtPointDiag))
                {
                    guardFailed = true;
                }
                else
                {
                    SendPhysicalMouseMove(screenX, screenY);
                    PressStepModifiers(modSpecs, out pressedMods);
                    if (pressedMods != null && pressedMods.Count > 0)
                    {
                        Thread.Sleep(15);
                    }
                    uint wheelFlag = isHoriz ? NativeMethods.MOUSEEVENTF_HWHEEL : NativeMethods.MOUSEEVENTF_WHEEL;
                    for (int r = 0; r < repeat; r++)
                    {
                        if (IsPanicStopRequested())
                        {
                            aborted = true;
                            break;
                        }
                        NativeMethods.INPUT[] wIn = new NativeMethods.INPUT[1];
                        wIn[0].type = NativeMethods.INPUT_MOUSE;
                        wIn[0].U.mi.dwFlags = wheelFlag;
                        wIn[0].U.mi.mouseData = unchecked((uint)delta);
                        wIn[0].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                        NativeMethods.SendInput(1, wIn, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
                        wheelDispatched = true;
                        if (r < repeat - 1)
                        {
                            Thread.Sleep(20);
                        }
                    }
                    if (!aborted)
                    {
                        methodUsed = hasModifiers
                            ? "Physical_SendInput_ModifierMouseWheel"
                            : fallbackMethodName;
                        if (ownsScope && wheelDispatched && !IsPanicStopRequested())
                        {
                            Thread.Sleep(20);
                        }
                    }
                }
            }
            finally
            {
                if (pressedMods != null && pressedMods.Count > 0)
                {
                    try { ReleaseStepModifiers(pressedMods); } catch { }
                }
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

            if (aborted) return false;
            if (guardFailed)
            {
                methodUsed = "FOREGROUND_OR_HITTEST_FAILED";
                if (before != null) before.FocusStolenForced = false;
                if (extraData != null)
                {
                    extraData["error"] = "FOREGROUND_OR_HITTEST_FAILED";
                    extraData["error_code"] = "FOREGROUND_OR_HITTEST_FAILED";
                    extraData["recovery_hint"] = "Finestra target non in foreground o occlusa al punto indicato: verifica posizione/stato con cu_observe.";
                    extraData["foreground_actual"] = fgActualDiag;
                    extraData["window_at_point"] = winAtPointDiag;
                }
                return false;
            }
            return true;
        }

        private bool ExecuteMouseWheel(
            IntPtr targetHwnd,
            Dictionary<string, object> p,
            FocusTelemetryState before,
            out string methodUsed,
            out string reasonUsed,
            Dictionary<string, object> extraData)
        {
            methodUsed = "None";
            reasonUsed = "";
            NativeMethods.RECT winRect;
            NativeMethods.GetWindowRect(targetHwnd, out winRect);
            int winW = Math.Max(1, winRect.Right - winRect.Left);
            int winH = Math.Max(1, winRect.Bottom - winRect.Top);
            long winArea = (long)winW * (long)winH;

            int screenX, screenY, winX, winY;
            bool wheelIsScreen, wheelAutoScreen;
            TryResolveSpatialPoint(
                p,
                targetHwnd,
                new string[] { "x" },
                new string[] { "y" },
                new string[] { "anchor", "position" },
                true,
                true,
                winW / 2,
                winH / 2,
                out screenX,
                out screenY,
                out winX,
                out winY,
                out wheelIsScreen,
                out wheelAutoScreen);
            if (wheelAutoScreen && extraData != null)
            {
                extraData["auto_detected_screen_coords"] = true;
            }
            bool hasExplicitDelta = p != null && ((p.ContainsKey("delta") && p["delta"] != null) || (p.ContainsKey("wheel_delta") && p["wheel_delta"] != null));
            bool hasExplicitRepeat = p != null && ((p.ContainsKey("amount") && p["amount"] != null) || (p.ContainsKey("repeat") && p["repeat"] != null) || (p.ContainsKey("count") && p["count"] != null));
            string wheelDir = GetStringParam(p, "direction", "").Trim().ToLowerInvariant();
            int defaultDelta = -120;
            bool dirHoriz = false;
            int dirSign = 0;
            if (wheelDir.Length > 0)
            {
                if (wheelDir == "up" || wheelDir == "page_up") { dirSign = 1; }
                else if (wheelDir == "down" || wheelDir == "page_down") { dirSign = -1; }
                else if (wheelDir == "left" || wheelDir == "page_left") { dirSign = -1; dirHoriz = true; }
                else if (wheelDir == "right" || wheelDir == "page_right") { dirSign = 1; dirHoriz = true; }
                if (!hasExplicitDelta && dirSign != 0)
                {
                    defaultDelta = dirSign * 120;
                }
            }
            int delta = GetIntParam(p, "delta", GetIntParam(p, "wheel_delta", defaultDelta));
            if (delta == 0) delta = (dirSign != 0) ? (dirSign * 120) : -120;
            int repeat = Math.Max(1, Math.Min(50, GetIntParam(p, "amount", GetIntParam(p, "repeat", GetIntParam(p, "count", 1)))));
            if (hasExplicitDelta && !hasExplicitRepeat && Math.Abs(delta) >= 240)
            {
                if (dirSign != 0 && delta > 0)
                {
                    delta = dirSign * delta;
                }
                repeat = Math.Max(1, Math.Min(50, (int)Math.Round(Math.Abs(delta) / 120.0)));
                delta = (delta >= 0) ? 120 : -120;
            }
            string axis = GetStringParam(p, "axis", dirHoriz ? "horizontal" : "vertical").Trim().ToLowerInvariant();
            bool isHoriz = (axis == "horizontal" || axis == "h" || axis == "x");

            List<HeldKeyEntry> modSpecs;
            List<string> modLabels;
            bool hasModifiers = TryParseModifiersParam(p, out modSpecs, out modLabels);

            IntPtr hitChildHwnd = ResolveChildWindowAtScreenPoint(targetHwnd, screenX, screenY, winArea);
            string rawWheelAction = GetStringParam(p, "raw_action", GetStringParam(p, "action", GetStringParam(p, "op", GetStringParam(p, "type", "")))).Trim().ToLowerInvariant();
            bool isNonPostMsgWin = IsLikelyNonPostMessageWindow(hitChildHwnd);
            bool allowFg = GetBoolParam(p, "allow_foreground_fallback", GetBoolParam(p, "allow_physical_fallback", false));
            bool forceFg = GetBoolParam(p, "force_foreground_fallback", false) || GetBoolParam(p, "atomic_physical", false);
            bool usePhysicalWheel = forceFg || _physicalScopeDepth > 0 || hasModifiers || HasAnyHeldPhysicalInput() || (allowFg && isNonPostMsgWin);

            if (!forceFg && _physicalScopeDepth == 0 && !hasModifiers && !HasAnyHeldPhysicalInput() &&
                (rawWheelAction != "mouse_wheel" || isNonPostMsgWin))
            {
                string uiaScrollMethod;
                if (TryUiaScrollForWindow(targetHwnd, hitChildHwnd, screenX, screenY, p, delta, isHoriz, repeat, out uiaScrollMethod, extraData))
                {
                    methodUsed = uiaScrollMethod;
                    if (extraData != null)
                    {
                        extraData["hwnd"] = FormatHwnd(targetHwnd);
                        extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                        extraData["delta"] = delta;
                        if (repeat > 1) extraData["repeat"] = repeat;
                        if (isHoriz) extraData["axis"] = "horizontal";
                        extraData["window_x"] = winX;
                        extraData["window_y"] = winY;
                        extraData["screen_x"] = screenX;
                        extraData["screen_y"] = screenY;
                    }
                    return true;
                }
            }

            if (!usePhysicalWheel && isNonPostMsgWin)
            {
                methodUsed = "None";
                if (extraData != null)
                {
                    extraData["hwnd"] = FormatHwnd(targetHwnd);
                    extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                    extraData["delta"] = delta;
                    if (repeat > 1) extraData["repeat"] = repeat;
                    if (isHoriz) extraData["axis"] = "horizontal";
                    extraData["window_x"] = winX;
                    extraData["window_y"] = winY;
                    extraData["screen_x"] = screenX;
                    extraData["screen_y"] = screenY;
                    bool wasAtExtreme = extraData.ContainsKey("scroll_at_extreme") && extraData["scroll_at_extreme"] is bool && (bool)extraData["scroll_at_extreme"];
                    if (wasAtExtreme)
                    {
                        extraData["error_code"] = "SCROLL_AT_EXTREME";
                        extraData["error"] = "UIA ScrollPattern container is already at the scroll extreme in the requested direction and background PostMessage is unsupported on this window.";
                        extraData["recovery_hint"] = "Il contenitore UIA e gia a fine corsa nella direzione richiesta; se devi scrollare un altro pannello indica coordinate (x,y) sul pannello desiderato oppure usa allow_foreground_fallback:true / atomic_physical:true.";
                    }
                    else
                    {
                        extraData["error_code"] = "SCROLL_UNSUPPORTED_IN_BACKGROUND";
                        extraData["error"] = "Target window does not support background WM_MOUSEWHEEL via PostMessage and no UIA ScrollPattern reacted.";
                        extraData["recovery_hint"] = "La finestra non supporta scroll in background via PostMessage e nessun ScrollPattern UIA ha reagito: riprova con allow_foreground_fallback:true o atomic_physical:true (oppure targetta il contenitore scrollabile).";
                    }
                }
                return false;
            }

            byte[] beforeWheelFp = TryCaptureWindowVisualFingerprint(targetHwnd);

            if (usePhysicalWheel)
            {
                if (!TryDispatchPhysicalMouseWheel(
                    targetHwnd,
                    p,
                    before,
                    ref screenX,
                    ref screenY,
                    delta,
                    isHoriz,
                    repeat,
                    hasModifiers,
                    modSpecs,
                    hasModifiers ? "MODIFIER_MOUSE_COMBO" : "UIA_PATTERN_UNAVAILABLE",
                    "ForegroundFallback_SendInput_MouseWheel",
                    out methodUsed,
                    out reasonUsed,
                    extraData))
                {
                    return false;
                }
            }
            else
            {
                uint wmWheel = isHoriz ? NativeMethods.WM_MOUSEHWHEEL : NativeMethods.WM_MOUSEWHEEL;
                IntPtr wParam = NativeMethods.MakeWParam(0, delta);
                IntPtr lParam = NativeMethods.MakeLParam(screenX, screenY);

                for (int r = 0; r < repeat; r++)
                {
                    if (IsPanicStopRequested()) return false;
                    NativeMethods.PostMessage(hitChildHwnd, wmWheel, wParam, lParam);
                    if (r < repeat - 1) Thread.Sleep(15);
                }
                methodUsed = isHoriz ? "Win32_PostMessage_WM_MOUSEHWHEEL" : "Win32_PostMessage_WM_MOUSEWHEEL";
            }

            if (beforeWheelFp != null)
            {
                double diffPct;
                if (PollVisualDiffAfterScroll(targetHwnd, beforeWheelFp, out diffPct))
                {
                    if (diffPct == 0.0 && !usePhysicalWheel && (allowFg || forceFg))
                    {
                        if (extraData != null)
                        {
                            extraData["post_message_visual_diff_pct"] = 0.0;
                        }
                        if (!TryDispatchPhysicalMouseWheel(
                            targetHwnd,
                            p,
                            before,
                            ref screenX,
                            ref screenY,
                            delta,
                            isHoriz,
                            repeat,
                            hasModifiers,
                            modSpecs,
                            "SCROLL_NO_VISUAL_CHANGE",
                            "SendInput_MouseWheel_Fallback",
                            out methodUsed,
                            out reasonUsed,
                            extraData))
                        {
                            if (extraData != null)
                            {
                                extraData["hwnd"] = FormatHwnd(targetHwnd);
                                extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                                extraData["delta"] = delta;
                                if (repeat > 1) extraData["repeat"] = repeat;
                                if (isHoriz) extraData["axis"] = "horizontal";
                                extraData["window_x"] = winX;
                                extraData["window_y"] = winY;
                                extraData["screen_x"] = screenX;
                                extraData["screen_y"] = screenY;
                            }
                            return false;
                        }

                        double fallbackDiffPct;
                        if (PollVisualDiffAfterScroll(targetHwnd, beforeWheelFp, out fallbackDiffPct))
                        {
                            diffPct = fallbackDiffPct;
                        }
                    }

                    if (extraData != null)
                    {
                        extraData["hwnd"] = FormatHwnd(targetHwnd);
                        extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                        extraData["delta"] = delta;
                        if (repeat > 1) extraData["repeat"] = repeat;
                        if (isHoriz) extraData["axis"] = "horizontal";
                        if (hasModifiers && modLabels.Count > 0) extraData["modifiers"] = modLabels;
                        extraData["window_x"] = winX;
                        extraData["window_y"] = winY;
                        extraData["screen_x"] = screenX;
                        extraData["screen_y"] = screenY;
                        extraData["visual_diff_pct"] = diffPct;
                    }

                    if (diffPct == 0.0)
                    {
                        if (extraData != null)
                        {
                            extraData["scroll_no_visual_change"] = true;
                            extraData["no_visible_change"] = true;
                        }
                        if (!hasModifiers && rawWheelAction != "mouse_wheel")
                        {
                            if (extraData != null)
                            {
                                extraData["error_code"] = "SCROLL_NO_VISUAL_CHANGE";
                                extraData["error"] = "Scroll input was dispatched but no visual change occurred (visual_diff_pct=0).";
                                extraData["recovery_hint"] = "Nessuna variazione visiva dopo lo scroll (visual_diff_pct=0): il contenitore potrebbe essere gia a fine corsa oppure richiedere coordinate (x,y) sul pannello scrollabile / allow_foreground_fallback:true.";
                            }
                            return false;
                        }
                        if (extraData != null && !extraData.ContainsKey("hint"))
                        {
                            extraData["hint"] = "Wheel event dispatched with visual_diff_pct=0 (container may not be scrollable or already at extreme).";
                        }
                    }
                    return true;
                }
            }

            if (extraData != null)
            {
                extraData["hwnd"] = FormatHwnd(targetHwnd);
                extraData["target_child_hwnd"] = FormatHwnd(hitChildHwnd);
                extraData["delta"] = delta;
                if (repeat > 1) extraData["repeat"] = repeat;
                if (isHoriz) extraData["axis"] = "horizontal";
                if (hasModifiers && modLabels.Count > 0) extraData["modifiers"] = modLabels;
                extraData["window_x"] = winX;
                extraData["window_y"] = winY;
                extraData["screen_x"] = screenX;
                extraData["screen_y"] = screenY;
            }
            return true;
        }

        private bool TryUiaScrollForWindow(
            IntPtr targetHwnd,
            IntPtr hitChildHwnd,
            int screenX,
            int screenY,
            Dictionary<string, object> p,
            int delta,
            bool isHoriz,
            int repeat,
            out string methodUsed,
            Dictionary<string, object> extraData)
        {
            methodUsed = "None";
            EnsureZeroFocusMode();

            Dictionary<string, object> uiaParams = p != null
                ? new Dictionary<string, object>(p)
                : new Dictionary<string, object>();

            bool hasScrollSpec =
                (uiaParams.ContainsKey("direction") && uiaParams["direction"] != null && uiaParams["direction"].ToString().Trim().Length > 0) ||
                (uiaParams.ContainsKey("scroll_horizontal") && uiaParams["scroll_horizontal"] != null && uiaParams["scroll_horizontal"].ToString().Trim().Length > 0) ||
                (uiaParams.ContainsKey("scroll_vertical") && uiaParams["scroll_vertical"] != null && uiaParams["scroll_vertical"].ToString().Trim().Length > 0) ||
                uiaParams.ContainsKey("scroll_percent_h") ||
                uiaParams.ContainsKey("scroll_percent_v");

            if (!hasScrollSpec)
            {
                if (isHoriz)
                {
                    uiaParams["direction"] = (delta > 0) ? "right" : "left";
                }
                else
                {
                    uiaParams["direction"] = (delta > 0) ? "up" : "down";
                }
            }
            if (!uiaParams.ContainsKey("amount") && !uiaParams.ContainsKey("repeat") && !uiaParams.ContainsKey("count"))
            {
                int wheelNotches = Math.Max(1, Math.Abs(delta) / 120);
                uiaParams["repeat"] = Math.Max(1, Math.Min(30, repeat * wheelNotches));
            }

            uint winPid = 0;
            uint childPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetHwnd, out winPid);
            if (hitChildHwnd != IntPtr.Zero)
            {
                NativeMethods.GetWindowThreadProcessId(hitChildHwnd, out childPid);
            }

            // 1. Probe at (screenX, screenY) + walk up max 6 parents via ControlViewWalker
            IntPtr ptEl = UiaCom.ElementFromPoint(_uia2, screenX, screenY);
            if (ptEl != IntPtr.Zero)
            {
                IntPtr walker = IntPtr.Zero;
                IntPtr cur = ptEl;
                bool ownsCur = false;
                try
                {
                    int ptPid = UiaCom.GetElementProcessId(ptEl);
                    if (ptPid != 0 && (ptPid == (int)winPid || ptPid == (int)childPid))
                    {
                        walker = UiaCom.GetControlViewWalker(_uia2);
                        for (int depth = 0; depth <= 6; depth++)
                        {
                            IntPtr pat = UiaCom.ElementGetPattern(cur, UiaCom.UIA_ScrollPatternId);
                            if (pat != IntPtr.Zero)
                            {
                                UiaCom.SafeRelease(ref pat);
                                string m;
                                if (TryUiaScroll(cur, uiaParams, out m, extraData))
                                {
                                    methodUsed = m;
                                    if (extraData != null)
                                    {
                                        extraData["scroll_target_via"] = depth == 0 ? "uia_point" : "uia_point_ancestor";
                                    }
                                    return true;
                                }
                            }
                            if (depth == 6 || walker == IntPtr.Zero) break;
                            IntPtr par = UiaCom.WalkerGetParent(walker, cur);
                            if (ownsCur) UiaCom.SafeRelease(ref cur);
                            if (par == IntPtr.Zero)
                            {
                                cur = IntPtr.Zero;
                                ownsCur = false;
                                break;
                            }
                            cur = par;
                            ownsCur = true;
                            int curPid = UiaCom.GetElementProcessId(cur);
                            if (curPid == 0 || (curPid != (int)winPid && curPid != (int)childPid))
                            {
                                break;
                            }
                        }
                    }
                }
                finally
                {
                    if (ownsCur) UiaCom.SafeRelease(ref cur);
                    UiaCom.SafeRelease(ref walker);
                    UiaCom.SafeRelease(ref ptEl);
                }
            }

            // 2. Time-bounded BFS (max 150ms, max 150 nodes, max depth 7) in targetHwnd for largest visible ScrollPattern container
            IntPtr rootEl = UiaCom.ElementFromHandle(_uia2, targetHwnd);
            if (rootEl == IntPtr.Zero) return false;

            IntPtr bfsWalker = UiaCom.GetControlViewWalker(_uia2);
            if (bfsWalker == IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref rootEl);
                return false;
            }

            Stopwatch swBfs = Stopwatch.StartNew();
            Queue<KeyValuePair<IntPtr, int>> queue = new Queue<KeyValuePair<IntPtr, int>>();
            IntPtr bestEl = IntPtr.Zero;
            long bestArea = 0;
            int visited = 0;
            queue.Enqueue(new KeyValuePair<IntPtr, int>(rootEl, 0));
            rootEl = IntPtr.Zero; // ownership transferred to queue

            try
            {
                while (queue.Count > 0 && swBfs.ElapsedMilliseconds < 150 && visited < 150)
                {
                    KeyValuePair<IntPtr, int> item = queue.Dequeue();
                    IntPtr node = item.Key;
                    int depth = item.Value;
                    visited++;
                    bool keepNode = false;

                    try
                    {
                        if (!UiaCom.GetElementIsOffscreen(node) && UiaCom.GetElementIsEnabled(node))
                        {
                            NativeMethods.RECT rc = UiaCom.GetElementBounds(node);
                            int w = rc.Right - rc.Left;
                            int h = rc.Bottom - rc.Top;
                            if (w > 20 && h > 20)
                            {
                                IntPtr pat = UiaCom.ElementGetPattern(node, UiaCom.UIA_ScrollPatternId);
                                if (pat != IntPtr.Zero)
                                {
                                    UiaCom.SafeRelease(ref pat);
                                    long area = (long)w * (long)h;
                                    if (area > bestArea)
                                    {
                                        if (bestEl != IntPtr.Zero)
                                        {
                                            UiaCom.SafeRelease(ref bestEl);
                                        }
                                        bestEl = node;
                                        bestArea = area;
                                        keepNode = true;
                                    }
                                }
                            }
                        }

                        if (depth < 7 && swBfs.ElapsedMilliseconds < 150 && visited + queue.Count < 200)
                        {
                            IntPtr child = UiaCom.WalkerGetFirstChild(bfsWalker, node);
                            int childCount = 0;
                            while (child != IntPtr.Zero && childCount < 40 && swBfs.ElapsedMilliseconds < 150)
                            {
                                IntPtr next = UiaCom.WalkerGetNextSibling(bfsWalker, child);
                                queue.Enqueue(new KeyValuePair<IntPtr, int>(child, depth + 1));
                                child = next;
                                childCount++;
                            }
                            if (child != IntPtr.Zero)
                            {
                                UiaCom.SafeRelease(ref child);
                            }
                        }
                    }
                    finally
                    {
                        if (!keepNode)
                        {
                            UiaCom.SafeRelease(ref node);
                        }
                    }
                }

                if (bestEl != IntPtr.Zero)
                {
                    string m2;
                    if (TryUiaScroll(bestEl, uiaParams, out m2, extraData))
                    {
                        methodUsed = m2;
                        if (extraData != null)
                        {
                            extraData["scroll_target_via"] = "uia_window_bfs";
                        }
                        return true;
                    }
                }
                return false;
            }
            finally
            {
                while (queue.Count > 0)
                {
                    IntPtr rem = queue.Dequeue().Key;
                    UiaCom.SafeRelease(ref rem);
                }
                UiaCom.SafeRelease(ref bestEl);
                UiaCom.SafeRelease(ref bfsWalker);
                UiaCom.SafeRelease(ref rootEl);
            }
        }

        private static byte[] TryCaptureWindowVisualFingerprint(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd) || NativeMethods.IsIconic(hwnd))
            {
                return null;
            }
            try
            {
                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hwnd, out rc)) return null;
                int w = rc.Right - rc.Left;
                int h = rc.Bottom - rc.Top;
                if (w <= 8 || h <= 8) return null;
                using (Bitmap bmp = CaptureViaPrintWindow(hwnd, w, h))
                {
                    byte[] fp = ComputeThumbnailFingerprint32x32(bmp);
                    if (fp == null || fp.Length < 3) return null;
                    if (IsVisualFingerprintUniform(fp)) return null;
                    return fp;
                }
            }
            catch
            {
                return null;
            }
        }

        private static bool IsVisualFingerprintUniform(byte[] fp)
        {
            byte b0 = fp[0];
            byte g0 = fp[1];
            byte r0 = fp[2];
            for (int i = 3; i + 2 < fp.Length; i += 3)
            {
                int db = fp[i] - b0; if (db < 0) db = -db;
                int dg = fp[i + 1] - g0; if (dg < 0) dg = -dg;
                int dr = fp[i + 2] - r0; if (dr < 0) dr = -dr;
                if (db > 2 || dg > 2 || dr > 2) return false;
            }
            return true;
        }

        private static double ComputeFingerprintDiffPct(byte[] fpBefore, byte[] fpAfter)
        {
            int totalPixels = fpBefore.Length / 3;
            if (totalPixels <= 0) return 0.0;
            int diffPixels = 0;
            for (int i = 0; i + 2 < fpBefore.Length; i += 3)
            {
                int db = fpAfter[i] - fpBefore[i]; if (db < 0) db = -db;
                int dg = fpAfter[i + 1] - fpBefore[i + 1]; if (dg < 0) dg = -dg;
                int dr = fpAfter[i + 2] - fpBefore[i + 2]; if (dr < 0) dr = -dr;
                if (db > 6 || dg > 6 || dr > 6)
                {
                    diffPixels++;
                }
            }
            return Math.Round((diffPixels * 100.0) / (double)totalPixels, 1);
        }

        private bool PollVisualDiffAfterScroll(IntPtr targetHwnd, byte[] beforeFp, out double diffPct)
        {
            diffPct = 0.0;
            if (beforeFp == null || beforeFp.Length == 0) return false;

            const int maxWaitMs = 200;
            const int stepMs = 40;
            Stopwatch sw = Stopwatch.StartNew();
            bool capturedAny = false;

            while (true)
            {
                if (IsPanicStopRequested()) return capturedAny;
                long remaining = maxWaitMs - sw.ElapsedMilliseconds;
                if (capturedAny && remaining <= 0) break;
                int sleepMs = capturedAny ? (int)Math.Min(stepMs, remaining) : stepMs;
                if (sleepMs > 0)
                {
                    Thread.Sleep(sleepMs);
                }
                if (IsPanicStopRequested()) return capturedAny;

                byte[] afterFp = TryCaptureWindowVisualFingerprint(targetHwnd);
                if (afterFp == null || afterFp.Length != beforeFp.Length)
                {
                    return capturedAny;
                }

                capturedAny = true;
                diffPct = ComputeFingerprintDiffPct(beforeFp, afterFp);
                if (diffPct > 0.0)
                {
                    return true;
                }
                if (sw.ElapsedMilliseconds >= maxWaitMs)
                {
                    break;
                }
            }
            return capturedAny;
        }

        private bool TrySmartUiaClickAtPoint(
            IntPtr targetHwnd,
            IntPtr hitChildHwnd,
            int screenX,
            int screenY,
            long winArea,
            out string uiaMethod,
            out Dictionary<string, object> hitInfo)
        {
            uiaMethod = "None";
            hitInfo = null;
            EnsureZeroFocusMode();

            const long MaxSmartClickBudgetMs = 450;
            Stopwatch swBudget = Stopwatch.StartNew();

            uint winPid = 0;
            uint childPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetHwnd, out winPid);
            if (hitChildHwnd != IntPtr.Zero)
            {
                NativeMethods.GetWindowThreadProcessId(hitChildHwnd, out childPid);
            }

            IntPtr ptEl = UiaCom.ElementFromPoint(_uia2, screenX, screenY);
            if (ptEl == IntPtr.Zero) return false;

            IntPtr walker = IntPtr.Zero;
            IntPtr cur = ptEl;
            bool ownsCur = false;
            try
            {
                int elPid = UiaCom.GetElementProcessId(ptEl);
                if (elPid == 0 || (elPid != (int)winPid && elPid != (int)childPid))
                {
                    return false;
                }

                NativeMethods.RECT rc = UiaCom.GetElementBounds(ptEl);
                long area = (long)Math.Max(1, rc.Right - rc.Left) * (long)Math.Max(1, rc.Bottom - rc.Top);
                if (area < (winArea * 85) / 100)
                {
                    string m = null;
                    if (TryInvokeOrToggleHitElement(ptEl, false, out m))
                    {
                        hitInfo = BuildHitElementDict(ptEl, rc);
                        uiaMethod = "UIA_ElementFromPoint_" + m;
                        return true;
                    }
                }

                if (swBudget.ElapsedMilliseconds >= MaxSmartClickBudgetMs)
                {
                    return false;
                }

                // Lightweight parent walk (max 5 ancestors via ControlViewWalker) within 450ms budget
                walker = UiaCom.GetControlViewWalker(_uia2);
                if (walker == IntPtr.Zero) return false;

                for (int depth = 1; depth <= 5; depth++)
                {
                    if (swBudget.ElapsedMilliseconds >= MaxSmartClickBudgetMs)
                    {
                        break;
                    }

                    IntPtr par = UiaCom.WalkerGetParent(walker, cur);
                    if (ownsCur) UiaCom.SafeRelease(ref cur);
                    if (par == IntPtr.Zero)
                    {
                        cur = IntPtr.Zero;
                        ownsCur = false;
                        break;
                    }
                    cur = par;
                    ownsCur = true;

                    int parPid = UiaCom.GetElementProcessId(cur);
                    if (parPid == 0 || (parPid != (int)winPid && parPid != (int)childPid))
                    {
                        break;
                    }

                    if (!UiaCom.GetElementIsEnabled(cur) || UiaCom.GetElementIsOffscreen(cur))
                    {
                        continue;
                    }

                    NativeMethods.RECT parRc = UiaCom.GetElementBounds(cur);
                    int w = parRc.Right - parRc.Left;
                    int h = parRc.Bottom - parRc.Top;
                    if (w <= 0 || h <= 0) continue;

                    if (screenX < parRc.Left || screenX >= parRc.Right || screenY < parRc.Top || screenY >= parRc.Bottom)
                    {
                        continue;
                    }

                    long parArea = (long)w * (long)h;
                    if (parArea >= (winArea * 85) / 100)
                    {
                        break;
                    }

                    if (!HasActionableClickPattern(cur))
                    {
                        continue;
                    }

                    string m2 = null;
                    if (TryInvokeOrToggleHitElement(cur, true, out m2))
                    {
                        hitInfo = BuildHitElementDict(cur, parRc);
                        uiaMethod = "UIA_ElementFromPoint_" + m2;
                        return true;
                    }
                }

                return false;
            }
            finally
            {
                if (ownsCur) UiaCom.SafeRelease(ref cur);
                UiaCom.SafeRelease(ref walker);
                UiaCom.SafeRelease(ref ptEl);
            }
        }

        private bool HasActionableClickPattern(IntPtr el)
        {
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_InvokePatternId);
            if (pat != IntPtr.Zero) { UiaCom.SafeRelease(ref pat); return true; }

            pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_TogglePatternId);
            if (pat != IntPtr.Zero) { UiaCom.SafeRelease(ref pat); return true; }

            pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_SelectionItemPatternId);
            if (pat != IntPtr.Zero) { UiaCom.SafeRelease(ref pat); return true; }

            pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ExpandCollapsePatternId);
            if (pat != IntPtr.Zero) { UiaCom.SafeRelease(ref pat); return true; }

            int ct = UiaCom.GetElementControlType(el);
            string role = UiaCom.ControlTypeIdToRole(ct);
            if (role == "Button" || role == "MenuItem" || role == "SplitButton" ||
                role == "CheckBox" || role == "RadioButton" || role == "Hyperlink" || role == "TabItem")
            {
                pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_LegacyIAccessiblePatternId);
                if (pat != IntPtr.Zero) { UiaCom.SafeRelease(ref pat); return true; }
            }
            return false;
        }

        private bool TryInvokeOrToggleHitElement(IntPtr el, bool allowMsaa, out string patternMethod)
        {
            patternMethod = "None";
            int ct = UiaCom.GetElementControlType(el);
            if (ct == 50031)
            {
                // SplitButton: do not blindly trust InvokePattern on coordinate click; let PostMessage hit the exact (x,y)
                return false;
            }
            string m = null;
            if (TryUiaInvoke(el, out m)) { patternMethod = "Invoke"; return true; }
            if (TryUiaToggle(el, out m)) { patternMethod = "Toggle"; return true; }
            if (TryUiaSelectionItem(el, "select", out m)) { patternMethod = "Select"; return true; }
            if (TryUiaExpandCollapse(el, true, out m)) { patternMethod = "Expand"; return true; }
            if (allowMsaa)
            {
                string role = UiaCom.ControlTypeIdToRole(ct);
                if (role == "Button" || role == "MenuItem" ||
                    role == "CheckBox" || role == "RadioButton" || role == "Hyperlink" || role == "TabItem")
                {
                    if (TryMsaaDefaultAction(el, out m))
                    {
                        patternMethod = "MSAA_DoDefaultAction";
                        return true;
                    }
                }
            }
            return false;
        }

        private static Dictionary<string, object> BuildHitElementDict(IntPtr el, NativeMethods.RECT rc)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["hit_element_role"] = UiaCom.ControlTypeIdToRole(UiaCom.GetElementControlType(el));
            d["hit_element_name"] = UiaCom.GetElementName(el);
            d["hit_element_automation_id"] = UiaCom.GetElementAutomationId(el);
            d["hit_element_bounds"] = BuildBoundsDict(rc);
            return d;
        }

        private bool TryPhysicalElementClick(IntPtr el, out string methodUsed)
        {
            methodUsed = "None";
            NativeMethods.RECT rc = UiaCom.GetElementBounds(el);
            if (rc.Right <= rc.Left || rc.Bottom <= rc.Top) return false;
            int cx = (rc.Left + rc.Right) / 2;
            int cy = (rc.Top + rc.Bottom) / 2;
            IntPtr fgHwnd = NativeMethods.GetForegroundWindow();
            string fgActualDiag;
            string winAtPointDiag;
            if (!VerifyPreSendInputGuard(fgHwnd, true, cx, cy, out fgActualDiag, out winAtPointDiag))
            {
                return false;
            }
            ExecutePhysicalMouseClick(cx, cy, "left");
            methodUsed = "Physical_SendInput_Click";
            return true;
        }

        private static bool IsSameWindowOrPid(IntPtr candidateHwnd, IntPtr targetHwnd)
        {
            if (candidateHwnd == IntPtr.Zero || targetHwnd == IntPtr.Zero) return false;
            if (candidateHwnd == targetHwnd) return true;
            if (!NativeMethods.IsWindow(candidateHwnd) || !NativeMethods.IsWindow(targetHwnd)) return false;

            IntPtr candRoot = NativeMethods.GetAncestor(candidateHwnd, NativeMethods.GA_ROOT);
            IntPtr targetRoot = NativeMethods.GetAncestor(targetHwnd, NativeMethods.GA_ROOT);
            if (candRoot != IntPtr.Zero && targetRoot != IntPtr.Zero && candRoot == targetRoot)
            {
                return true;
            }

            uint candPid = 0;
            uint targetPid = 0;
            NativeMethods.GetWindowThreadProcessId(candidateHwnd, out candPid);
            NativeMethods.GetWindowThreadProcessId(targetHwnd, out targetPid);
            return candPid != 0 && candPid == targetPid;
        }

        private static string FormatWindowDiagnostic(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return "0x0";
            uint pid = 0;
            NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
            string title = NativeMethods.GetWindowTitle(hwnd);
            if (!string.IsNullOrEmpty(title) && title.Length > 80)
            {
                title = title.Substring(0, 80);
            }
            return FormatHwnd(hwnd) + " (pid=" + pid + ", title=\"" + (title ?? "").Replace("\"", "'") + "\")";
        }

        private bool AcquireForegroundReliable(IntPtr targetHwnd)
        {
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return false;
            }
            if (IsWin32TrackingMenuWindow(targetHwnd))
            {
                return true;
            }

            if (NativeMethods.IsIconic(targetHwnd))
            {
                NativeMethods.ShowWindow(targetHwnd, NativeMethods.SW_RESTORE);
                Thread.Sleep(120);
            }

            if (IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd))
            {
                return true;
            }

            bool skipAltTapOrSwitch = IsShellWindow(targetHwnd) ||
                IsTransientMenuOrPopupWindow(targetHwnd) ||
                IsKeyCurrentlyHeld(NativeMethods.VK_MENU) ||
                IsKeyCurrentlyHeld(NativeMethods.VK_LMENU) ||
                IsKeyCurrentlyHeld(NativeMethods.VK_RMENU);

            IntPtr fgHwnd = NativeMethods.GetForegroundWindow();
            uint dummyPid = 0;
            uint fgThreadId = (fgHwnd != IntPtr.Zero) ? NativeMethods.GetWindowThreadProcessId(fgHwnd, out dummyPid) : 0;
            uint currentThreadId = NativeMethods.GetCurrentThreadId();
            uint targetThreadId = NativeMethods.GetWindowThreadProcessId(targetHwnd, out dummyPid);

            bool attachedFg = false;
            bool attachedTarget = false;
            try
            {
                if (fgThreadId != 0 && fgThreadId != currentThreadId)
                {
                    attachedFg = NativeMethods.AttachThreadInput(currentThreadId, fgThreadId, true);
                }
                if (targetThreadId != 0 && targetThreadId != currentThreadId && targetThreadId != fgThreadId)
                {
                    attachedTarget = NativeMethods.AttachThreadInput(currentThreadId, targetThreadId, true);
                }
                NativeMethods.BringWindowToTop(targetHwnd);
                NativeMethods.SetForegroundWindow(targetHwnd);
            }
            finally
            {
                if (attachedTarget)
                {
                    NativeMethods.AttachThreadInput(currentThreadId, targetThreadId, false);
                }
                if (attachedFg)
                {
                    NativeMethods.AttachThreadInput(currentThreadId, fgThreadId, false);
                }
            }

            if (IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd))
            {
                return true;
            }
            if (skipAltTapOrSwitch)
            {
                return IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd);
            }

            NativeMethods.SwitchToThisWindow(targetHwnd, true);
            if (!IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd))
            {
                NativeMethods.INPUT[] altTap = new NativeMethods.INPUT[2];
                altTap[0].type = NativeMethods.INPUT_KEYBOARD;
                altTap[0].U.ki.wVk = NativeMethods.VK_MENU;
                altTap[0].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                altTap[1].type = NativeMethods.INPUT_KEYBOARD;
                altTap[1].U.ki.wVk = NativeMethods.VK_MENU;
                altTap[1].U.ki.dwFlags = NativeMethods.KEYEVENTF_KEYUP;
                altTap[1].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                NativeMethods.SendInput(2, altTap, Marshal.SizeOf(typeof(NativeMethods.INPUT)));

                NativeMethods.BringWindowToTop(targetHwnd);
                NativeMethods.SetForegroundWindow(targetHwnd);
            }

            Stopwatch pollSw = Stopwatch.StartNew();
            while (pollSw.ElapsedMilliseconds < 150)
            {
                if (IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd))
                {
                    return true;
                }
                Thread.Sleep(25);
            }

            return IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd);
        }

        private static bool IsWindowAtPointMatching(IntPtr targetHwnd, int screenX, int screenY)
        {
            NativeMethods.POINT pt = new NativeMethods.POINT();
            pt.X = screenX;
            pt.Y = screenY;
            IntPtr hitHwnd = NativeMethods.WindowFromPoint(pt);
            if (hitHwnd == IntPtr.Zero) return false;
            IntPtr rootHit = NativeMethods.GetAncestor(hitHwnd, NativeMethods.GA_ROOT);
            IntPtr effectiveHit = (rootHit != IntPtr.Zero) ? rootHit : hitHwnd;
            return IsSameWindowOrPid(effectiveHit, targetHwnd);
        }

        private static void EnsureWindowVisibleAtPoint(IntPtr targetHwnd, int screenX, int screenY)
        {
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return;
            }
            if (IsShellWindow(targetHwnd) || IsTransientMenuOrPopupWindow(targetHwnd) || IsTopMostWindow(targetHwnd))
            {
                return;
            }

            // 1. Fast-path 0ms: already visible at target point
            if (IsWindowAtPointMatching(targetHwnd, screenX, screenY))
            {
                return;
            }

            // 2. Force Z-order to top without moving/resizing
            NativeMethods.SetWindowPos(
                targetHwnd,
                NativeMethods.HWND_TOP,
                0, 0, 0, 0,
                NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOSIZE);
            Thread.Sleep(25);

            if (IsWindowAtPointMatching(targetHwnd, screenX, screenY))
            {
                return;
            }

            // 3. Safe non-persistent TOPMOST -> NOTOPMOST bounce + SetForegroundWindow
            NativeMethods.SetWindowPos(
                targetHwnd,
                NativeMethods.HWND_TOPMOST,
                0, 0, 0, 0,
                NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOSIZE);
            NativeMethods.SetWindowPos(
                targetHwnd,
                NativeMethods.HWND_NOTOPMOST,
                0, 0, 0, 0,
                NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOSIZE);
            NativeMethods.SetForegroundWindow(targetHwnd);

            // 4. Short polling (max ~150ms, step 20ms) until both WindowFromPoint and Foreground match
            Stopwatch pollSw = Stopwatch.StartNew();
            while (pollSw.ElapsedMilliseconds < 150)
            {
                if (IsWindowAtPointMatching(targetHwnd, screenX, screenY) &&
                    IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd))
                {
                    return;
                }
                Thread.Sleep(20);
            }
        }

        private static bool VerifyPreSendInputGuard(
            IntPtr targetHwnd,
            bool checkHitTest,
            int screenX,
            int screenY,
            out string foregroundActualDiag,
            out string windowAtPointDiag)
        {
            IntPtr fgActual = NativeMethods.GetForegroundWindow();
            foregroundActualDiag = FormatWindowDiagnostic(fgActual);
            windowAtPointDiag = "";

            bool isShellOrTransient = (targetHwnd != IntPtr.Zero) &&
                (IsShellWindow(targetHwnd) || IsTransientMenuOrPopupWindow(targetHwnd));
            bool fgOk = isShellOrTransient
                ? (checkHitTest || (fgActual != IntPtr.Zero && NativeMethods.IsWindow(fgActual)))
                : ((targetHwnd != IntPtr.Zero)
                    ? IsSameWindowOrPid(fgActual, targetHwnd)
                    : (fgActual != IntPtr.Zero && NativeMethods.IsWindow(fgActual)));

            bool hitOk = true;
            if (checkHitTest)
            {
                NativeMethods.POINT pt = new NativeMethods.POINT();
                pt.X = screenX;
                pt.Y = screenY;
                IntPtr hitHwnd = NativeMethods.WindowFromPoint(pt);
                IntPtr rootHit = (hitHwnd != IntPtr.Zero) ? NativeMethods.GetAncestor(hitHwnd, NativeMethods.GA_ROOT) : IntPtr.Zero;
                IntPtr effectiveHit = (rootHit != IntPtr.Zero) ? rootHit : hitHwnd;
                windowAtPointDiag = FormatWindowDiagnostic(effectiveHit);

                if (effectiveHit == IntPtr.Zero)
                {
                    hitOk = false;
                }
                else if (isShellOrTransient)
                {
                    hitOk = IsSameWindowOrPid(effectiveHit, targetHwnd) ||
                            IsShellWindow(effectiveHit) ||
                            IsTransientMenuOrPopupWindow(effectiveHit) ||
                            string.Equals(NativeMethods.GetWindowClass(effectiveHit), "tooltips_class32", StringComparison.OrdinalIgnoreCase);
                }
                else if (targetHwnd != IntPtr.Zero)
                {
                    hitOk = IsSameWindowOrPid(effectiveHit, targetHwnd);
                }
                else
                {
                    hitOk = IsSameWindowOrPid(effectiveHit, fgActual);
                }
            }

            return fgOk && hitOk;
        }

        private static bool IsLightDismissPopupClass(string cls)
        {
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "Microsoft.UI.Content.PopupWindowSiteBridge", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "Xaml_WindowedPopupClass", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "#32768", StringComparison.Ordinal);
        }

        private bool DismissSamePidLightDismissPopupsIfNeeded(
            IntPtr targetHwnd,
            Dictionary<string, object> p,
            out string dismissedHwndHex)
        {
            dismissedHwndHex = null;
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd) || IsTransientMenuOrPopupWindow(targetHwnd))
            {
                return false;
            }
            if (GetBoolParam(p, "keep_popup_open", false))
            {
                return false;
            }

            uint targetPid = 0;
            NativeMethods.GetWindowThreadProcessId(targetHwnd, out targetPid);
            if (targetPid == 0)
            {
                return false;
            }

            List<IntPtr> popups = new List<IntPtr>();
            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (hWnd == targetHwnd) return true;
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd)) return true;

                uint winPid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out winPid);
                if (winPid != targetPid) return true;

                string cls = NativeMethods.GetWindowClass(hWnd);
                if (!IsLightDismissPopupClass(cls)) return true;

                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc)) return true;
                if ((rc.Right - rc.Left) <= 4 || (rc.Bottom - rc.Top) <= 4) return true;

                popups.Add(hWnd);
                return true;
            });

            if (popups.Count == 0)
            {
                return false;
            }

            SetSuppressionEscHook(true);
            try
            {
                SendPhysicalVirtualKey(NativeMethods.VK_ESCAPE, false);
                Thread.Sleep(20);
            }
            finally
            {
                SetSuppressionEscHook(false);
            }

            IntPtr closedPopup = IntPtr.Zero;
            Stopwatch pollSw = Stopwatch.StartNew();
            while (true)
            {
                for (int i = 0; i < popups.Count; i++)
                {
                    IntPtr ph = popups[i];
                    if (!NativeMethods.IsWindow(ph) || !NativeMethods.IsWindowVisible(ph))
                    {
                        closedPopup = ph;
                        break;
                    }
                }
                if (closedPopup != IntPtr.Zero || pollSw.ElapsedMilliseconds >= 100)
                {
                    break;
                }
                Thread.Sleep(15);
            }

            if (closedPopup != IntPtr.Zero)
            {
                dismissedHwndHex = FormatHwnd(closedPopup);
                if (!IsSameWindowOrPid(NativeMethods.GetForegroundWindow(), targetHwnd))
                {
                    AcquireForegroundReliable(targetHwnd);
                }
                return true;
            }
            return false;
        }

        private Dictionary<string, object> BuildForegroundGuardFailureResponse(
            string actionName,
            IntPtr targetHwnd,
            bool inBatch,
            long elapsedMs,
            FocusTelemetryState before,
            string foregroundActualDiag,
            string windowAtPointDiag)
        {
            if (before != null)
            {
                before.FocusStolenForced = false;
            }
            Dictionary<string, object> errRes = new Dictionary<string, object>();
            errRes["ok"] = false;
            errRes["action"] = actionName;
            errRes["error_code"] = "FOREGROUND_OR_HITTEST_FAILED";
            errRes["error"] = "FOREGROUND_OR_HITTEST_FAILED";
            errRes["recovery_hint"] = "Finestra target non in foreground o occlusa al punto indicato: verifica posizione/stato con cu_observe.";
            errRes["foreground_actual"] = foregroundActualDiag ?? "0x0";
            if (!string.IsNullOrEmpty(windowAtPointDiag))
            {
                errRes["window_at_point"] = windowAtPointDiag;
            }
            if (targetHwnd != IntPtr.Zero)
            {
                errRes["hwnd"] = FormatHwnd(targetHwnd);
            }
            if (inBatch)
            {
                errRes["method_used"] = "FOREGROUND_OR_HITTEST_FAILED";
                errRes["duration_ms"] = elapsedMs;
                errRes["focus_stolen"] = false;
            }
            else
            {
                AttachAntiHallucinationTelemetry(errRes, "FOREGROUND_OR_HITTEST_FAILED", elapsedMs, targetHwnd, before);
            }
            return errRes;
        }

        // ====================================================================
        // 8. Foreground Physical Input Tools ("Zero-Focus First, Fallback On-Demand")
        // ====================================================================
        private int _physicalScopeDepth = 0;
        private PhysicalInteractionSnapshot _outerPhysicalSnapshot = null;

        private sealed class TargetZOrderEntry
        {
            public IntPtr TargetHwnd;
            public IntPtr HwndInsertAfter;
            public bool WasIconic;
        }

        private sealed class PhysicalInteractionSnapshot
        {
            public IntPtr TargetHwnd;
            public IntPtr FgBefore;
            public IntPtr HwndInsertAfter;
            public bool WasIconic;
            public bool HasCursorBefore;
            public NativeMethods.POINT CursorBefore;
            public bool RestoreCursor;
            public bool RestoreZOrder;
            public List<TargetZOrderEntry> AdditionalTargets;
        }

        private static PhysicalInteractionSnapshot CapturePhysicalSnapshot(IntPtr targetHwnd, Dictionary<string, object> p)
        {
            PhysicalInteractionSnapshot snap = new PhysicalInteractionSnapshot();
            snap.TargetHwnd = targetHwnd;
            snap.FgBefore = NativeMethods.GetForegroundWindow();
            snap.HwndInsertAfter = (targetHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetHwnd))
                ? NativeMethods.GetWindow(targetHwnd, NativeMethods.GW_HWNDPREV)
                : IntPtr.Zero;
            bool preRecordedIconic = p != null &&
                                     p.ContainsKey("_target_was_iconic") &&
                                     p["_target_was_iconic"] is bool &&
                                     (bool)p["_target_was_iconic"];
            snap.WasIconic = preRecordedIconic ||
                             (targetHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetHwnd) && NativeMethods.IsIconic(targetHwnd));
            NativeMethods.POINT pt;
            snap.HasCursorBefore = NativeMethods.GetCursorPos(out pt);
            snap.CursorBefore = pt;
            snap.RestoreCursor = GetBoolParam(p, "restore_cursor", true);
            snap.RestoreZOrder = GetBoolParam(p, "restore_z_order", true);
            return snap;
        }

        private static void TrackPhysicalTargetWindow(PhysicalInteractionSnapshot snap, IntPtr targetHwnd, bool wasIconic)
        {
            if (snap == null || targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return;
            }
            if (snap.TargetHwnd == IntPtr.Zero)
            {
                snap.TargetHwnd = targetHwnd;
                snap.HwndInsertAfter = NativeMethods.GetWindow(targetHwnd, NativeMethods.GW_HWNDPREV);
                if (wasIconic || NativeMethods.IsIconic(targetHwnd))
                {
                    snap.WasIconic = true;
                }
                return;
            }
            if (snap.TargetHwnd == targetHwnd)
            {
                return;
            }
            if (snap.AdditionalTargets == null)
            {
                snap.AdditionalTargets = new List<TargetZOrderEntry>();
            }
            for (int i = 0; i < snap.AdditionalTargets.Count; i++)
            {
                if (snap.AdditionalTargets[i] != null && snap.AdditionalTargets[i].TargetHwnd == targetHwnd)
                {
                    return;
                }
            }
            TargetZOrderEntry entry = new TargetZOrderEntry();
            entry.TargetHwnd = targetHwnd;
            entry.HwndInsertAfter = NativeMethods.GetWindow(targetHwnd, NativeMethods.GW_HWNDPREV);
            entry.WasIconic = wasIconic || NativeMethods.IsIconic(targetHwnd);
            snap.AdditionalTargets.Add(entry);
        }

        private bool WaitForUserMicroIdle(int requiredIdleMs, int maxWaitMs)
        {
            Stopwatch waitSw = Stopwatch.StartNew();
            while (waitSw.ElapsedMilliseconds < maxWaitMs)
            {
                if (IsPanicStopRequested())
                {
                    return false;
                }
                NativeMethods.LASTINPUTINFO lii = new NativeMethods.LASTINPUTINFO();
                lii.cbSize = (uint)Marshal.SizeOf(typeof(NativeMethods.LASTINPUTINFO));
                if (!NativeMethods.GetLastInputInfo(ref lii))
                {
                    return true;
                }
                uint nowTick = NativeMethods.GetTickCount();
                uint idleMs = unchecked(nowTick - lii.dwTime);
                if (idleMs >= (uint)requiredIdleMs)
                {
                    return true;
                }
                int remaining = maxWaitMs - (int)waitSw.ElapsedMilliseconds;
                if (remaining <= 0)
                {
                    break;
                }
                Thread.Sleep(Math.Min(40, remaining));
            }
            return !IsPanicStopRequested();
        }

        private static void RestoreForegroundWindowReliable(IntPtr fgBefore)
        {
            if (fgBefore == IntPtr.Zero || !NativeMethods.IsWindow(fgBefore))
            {
                return;
            }
            IntPtr fgAfter = NativeMethods.GetForegroundWindow();
            if (fgAfter == fgBefore)
            {
                return;
            }
            uint dummyPid = 0;
            uint fgTid = fgAfter != IntPtr.Zero ? NativeMethods.GetWindowThreadProcessId(fgAfter, out dummyPid) : 0;
            uint prevTid = NativeMethods.GetWindowThreadProcessId(fgBefore, out dummyPid);
            uint curTid = NativeMethods.GetCurrentThreadId();
            bool attachedFg = false;
            bool attachedPrev = false;
            try
            {
                if (fgTid != 0 && fgTid != curTid)
                {
                    attachedFg = NativeMethods.AttachThreadInput(curTid, fgTid, true);
                }
                if (prevTid != 0 && prevTid != curTid && prevTid != fgTid)
                {
                    attachedPrev = NativeMethods.AttachThreadInput(curTid, prevTid, true);
                }
                NativeMethods.SetForegroundWindow(fgBefore);
            }
            finally
            {
                if (attachedPrev)
                {
                    NativeMethods.AttachThreadInput(curTid, prevTid, false);
                }
                if (attachedFg)
                {
                    NativeMethods.AttachThreadInput(curTid, fgTid, false);
                }
            }
        }

        private static void RestoreSingleTargetZOrder(IntPtr targetHwnd, IntPtr hwndInsertAfter, bool wasIconic, IntPtr fgBefore)
        {
            if (targetHwnd == IntPtr.Zero || !NativeMethods.IsWindow(targetHwnd))
            {
                return;
            }
            if (IsShellWindow(targetHwnd) || IsTransientMenuOrPopupWindow(targetHwnd))
            {
                return;
            }
            if (wasIconic)
            {
                NativeMethods.ShowWindow(targetHwnd, NativeMethods.SW_SHOWMINNOACTIVE);
                return;
            }
            if (fgBefore != IntPtr.Zero && fgBefore == targetHwnd)
            {
                return;
            }

            IntPtr insertAfter = IntPtr.Zero;
            if (hwndInsertAfter != IntPtr.Zero &&
                hwndInsertAfter != targetHwnd &&
                NativeMethods.IsWindow(hwndInsertAfter))
            {
                insertAfter = hwndInsertAfter;
            }
            else if (fgBefore != IntPtr.Zero &&
                     fgBefore != targetHwnd &&
                     NativeMethods.IsWindow(fgBefore))
            {
                insertAfter = fgBefore;
            }

            if (insertAfter != IntPtr.Zero)
            {
                NativeMethods.SetWindowPos(
                    targetHwnd,
                    insertAfter,
                    0, 0, 0, 0,
                    NativeMethods.SWP_NOMOVE | NativeMethods.SWP_NOSIZE | NativeMethods.SWP_NOACTIVATE);
            }
        }

        private void RestorePhysicalSnapshot(PhysicalInteractionSnapshot snap, bool skipZOrderRestore = false)
        {
            if (snap == null) return;
            bool isTargetUserPinned = _focusTelemetry != null &&
                                      snap.TargetHwnd != IntPtr.Zero &&
                                      _focusTelemetry.IsUserPinnedForeground(snap.TargetHwnd);
            try
            {
                if (snap.RestoreCursor && snap.HasCursorBefore)
                {
                    SendPhysicalMouseMove(snap.CursorBefore.X, snap.CursorBefore.Y);
                }
            }
            catch
            {
            }

            if (skipZOrderRestore || isTargetUserPinned)
            {
                return;
            }

            try
            {
                if (snap.RestoreZOrder)
                {
                    bool hasMainTarget = snap.TargetHwnd != IntPtr.Zero && NativeMethods.IsWindow(snap.TargetHwnd);
                    bool hasAdditional = snap.AdditionalTargets != null && snap.AdditionalTargets.Count > 0;
                    bool hasFgBefore = snap.FgBefore != IntPtr.Zero && NativeMethods.IsWindow(snap.FgBefore);

                    if (hasMainTarget || hasAdditional)
                    {
                        Thread.Sleep(20);
                    }

                    // Restore FgBefore FIRST so subsequent SetWindowPos(..., SWP_NOACTIVATE)
                    // restores each target's exact relative Z-order without disturbing FgBefore.
                    bool shouldRestoreFg = hasFgBefore && (snap.FgBefore != snap.TargetHwnd || hasAdditional || snap.WasIconic);
                    if (shouldRestoreFg)
                    {
                        RestoreForegroundWindowReliable(snap.FgBefore);
                    }

                    if (hasAdditional)
                    {
                        for (int i = snap.AdditionalTargets.Count - 1; i >= 0; i--)
                        {
                            TargetZOrderEntry entry = snap.AdditionalTargets[i];
                            if (entry != null)
                            {
                                RestoreSingleTargetZOrder(entry.TargetHwnd, entry.HwndInsertAfter, entry.WasIconic, snap.FgBefore);
                            }
                        }
                    }

                    if (hasMainTarget)
                    {
                        RestoreSingleTargetZOrder(snap.TargetHwnd, snap.HwndInsertAfter, snap.WasIconic, snap.FgBefore);
                    }

                    if (shouldRestoreFg && NativeMethods.GetForegroundWindow() != snap.FgBefore)
                    {
                        RestoreForegroundWindowReliable(snap.FgBefore);
                    }
                }
            }
            catch
            {
            }
        }

        private bool SleepWithPanicCheck(int totalMs)
        {
            if (totalMs <= 0)
            {
                return !IsPanicStopRequested();
            }
            int elapsed = 0;
            int sinceHeartbeat = 0;
            while (elapsed < totalMs)
            {
                if (IsPanicStopRequested())
                {
                    return false;
                }
                int chunk = Math.Min(30, totalMs - elapsed);
                Thread.Sleep(chunk);
                elapsed += chunk;
                sinceHeartbeat += chunk;
                if (_physicalScopeDepth > 0 && sinceHeartbeat >= 1000)
                {
                    HeartbeatPhysicalScope(4500);
                    sinceHeartbeat = 0;
                }
            }
            return !IsPanicStopRequested();
        }

        private static bool TryResolveSpecialKeyToken(string rawToken, out ushort vk, out bool isExtended)
        {
            vk = 0;
            isExtended = false;
            if (string.IsNullOrEmpty(rawToken))
            {
                return false;
            }
            string t = rawToken.Trim();
            if (t.Length >= 2 && t[0] == '{' && t[t.Length - 1] == '}')
            {
                t = t.Substring(1, t.Length - 2).Trim();
            }
            t = t.ToUpperInvariant();
            switch (t)
            {
                case "DOWN":
                    vk = NativeMethods.VK_DOWN;
                    isExtended = true;
                    return true;
                case "UP":
                    vk = NativeMethods.VK_UP;
                    isExtended = true;
                    return true;
                case "LEFT":
                    vk = NativeMethods.VK_LEFT;
                    isExtended = true;
                    return true;
                case "RIGHT":
                    vk = NativeMethods.VK_RIGHT;
                    isExtended = true;
                    return true;
                case "ENTER":
                case "RETURN":
                case "CR":
                    vk = NativeMethods.VK_RETURN;
                    isExtended = false;
                    return true;
                case "TAB":
                    vk = NativeMethods.VK_TAB;
                    isExtended = false;
                    return true;
                case "ESC":
                case "ESCAPE":
                    vk = NativeMethods.VK_ESCAPE;
                    isExtended = false;
                    return true;
                case "SPACE":
                case "SPACEBAR":
                    vk = NativeMethods.VK_SPACE;
                    isExtended = false;
                    return true;
                case "BACKSPACE":
                case "BS":
                case "BKSP":
                case "BACK":
                    vk = NativeMethods.VK_BACK;
                    isExtended = false;
                    return true;
                case "DELETE":
                case "DEL":
                    vk = NativeMethods.VK_DELETE;
                    isExtended = true;
                    return true;
                case "HOME":
                    vk = NativeMethods.VK_HOME;
                    isExtended = true;
                    return true;
                case "END":
                    vk = NativeMethods.VK_END;
                    isExtended = true;
                    return true;
                case "PGUP":
                case "PAGEUP":
                case "PAGE_UP":
                case "PRIOR":
                    vk = NativeMethods.VK_PRIOR;
                    isExtended = true;
                    return true;
                case "PGDN":
                case "PAGEDOWN":
                case "PAGE_DOWN":
                case "NEXT":
                    vk = NativeMethods.VK_NEXT;
                    isExtended = true;
                    return true;
                default:
                    return false;
            }
        }

        private static bool ContainsPhysicalEscToken(string text, ArrayList keys, bool parseTokens)
        {
            if (!string.IsNullOrEmpty(text))
            {
                if (text.IndexOf((char)27) >= 0) return true;
                if (parseTokens &&
                    (text.IndexOf("{ESC}", StringComparison.OrdinalIgnoreCase) >= 0 ||
                     text.IndexOf("{ESCAPE}", StringComparison.OrdinalIgnoreCase) >= 0))
                {
                    return true;
                }
            }
            if (keys != null)
            {
                for (int i = 0; i < keys.Count; i++)
                {
                    object item = keys[i];
                    if (item == null) continue;
                    string s = item.ToString();
                    ushort vk;
                    bool ext;
                    if (TryResolveAnyKeyToken(s, out vk, out ext) && vk == NativeMethods.VK_ESCAPE)
                    {
                        return true;
                    }
                    List<HeldKeyEntry> chord;
                    if (TryParseKeyChord(s, out chord))
                    {
                        for (int ci = 0; ci < chord.Count; ci++)
                        {
                            if (chord[ci].Vk == NativeMethods.VK_ESCAPE) return true;
                        }
                    }
                    if (s.IndexOf((char)27) >= 0 ||
                        s.IndexOf("{ESC}", StringComparison.OrdinalIgnoreCase) >= 0 ||
                        s.IndexOf("{ESCAPE}", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        private static void SendPhysicalVirtualKey(ushort vk, bool isExtended)
        {
            ushort scan = (ushort)(NativeMethods.MapVirtualKeyW((uint)vk, NativeMethods.MAPVK_VK_TO_VSC) & 0xFFFF);
            uint baseFlags = isExtended ? NativeMethods.KEYEVENTF_EXTENDEDKEY : 0u;
            NativeMethods.INPUT[] inputs = new NativeMethods.INPUT[2];
            inputs[0].type = NativeMethods.INPUT_KEYBOARD;
            inputs[0].U.ki.wVk = vk;
            inputs[0].U.ki.wScan = scan;
            inputs[0].U.ki.dwFlags = baseFlags;
            inputs[0].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;

            inputs[1].type = NativeMethods.INPUT_KEYBOARD;
            inputs[1].U.ki.wVk = vk;
            inputs[1].U.ki.wScan = scan;
            inputs[1].U.ki.dwFlags = baseFlags | NativeMethods.KEYEVENTF_KEYUP;
            inputs[1].U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;

            NativeMethods.SendInput(2, inputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
        }

        private static void ExecutePhysicalTextWithOptionalTokens(string text, bool parseTokens, bool pressEnter)
        {
            if (!parseTokens || string.IsNullOrEmpty(text))
            {
                ExecutePhysicalUnicodeTyping(text, pressEnter);
                return;
            }

            StringBuilder literalBuf = new StringBuilder();
            int i = 0;
            while (i < text.Length)
            {
                if (text[i] == '{')
                {
                    int closeIdx = text.IndexOf('}', i + 1);
                    if (closeIdx > i)
                    {
                        string candidate = text.Substring(i, closeIdx - i + 1);
                        ushort vk;
                        bool isExt;
                        if (TryResolveSpecialKeyToken(candidate, out vk, out isExt))
                        {
                            if (literalBuf.Length > 0)
                            {
                                ExecutePhysicalUnicodeTyping(literalBuf.ToString(), false);
                                literalBuf.Length = 0;
                            }
                            SendPhysicalVirtualKey(vk, isExt);
                            i = closeIdx + 1;
                            continue;
                        }
                    }
                }
                literalBuf.Append(text[i]);
                i++;
            }

            if (literalBuf.Length > 0)
            {
                ExecutePhysicalUnicodeTyping(literalBuf.ToString(), false);
            }

            if (pressEnter)
            {
                SendPhysicalVirtualKey(NativeMethods.VK_RETURN, false);
            }
        }

        private static bool IsPureModifierKeyToken(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return false;
            string s = CanonicalizeSingleKeyAlias(raw.Trim());
            string low = s.ToLowerInvariant();
            return low == "ctrl" || low == "ctl" || low == "control" || low == "lctrl" || low == "rctrl" ||
                   low == "alt" || low == "option" || low == "opt" || low == "lalt" || low == "ralt" ||
                   low == "shift" || low == "lshift" || low == "rshift" ||
                   low == "win" || low == "windows" || low == "winkey" || low == "lwin" || low == "rwin" ||
                   low == "meta" || low == "cmd" || low == "command" || low == "super";
        }

        private bool ExecutePhysicalKeyList(ArrayList keysList, int intervalMs, out int sentCount)
        {
            sentCount = 0;
            if (keysList == null || keysList.Count == 0)
            {
                return true;
            }
            if (keysList.Count >= 2)
            {
                bool canCollapseChord = true;
                string[] parts = new string[keysList.Count];
                for (int ci = 0; ci < keysList.Count; ci++)
                {
                    string tok = keysList[ci] != null ? keysList[ci].ToString().Trim() : "";
                    if (tok.Length == 0 || tok.IndexOf('+') >= 0)
                    {
                        canCollapseChord = false;
                        break;
                    }
                    bool isMod = IsPureModifierKeyToken(tok);
                    if (ci < keysList.Count - 1)
                    {
                        if (!isMod)
                        {
                            canCollapseChord = false;
                            break;
                        }
                    }
                    else
                    {
                        if (isMod)
                        {
                            canCollapseChord = false;
                            break;
                        }
                    }
                    parts[ci] = tok;
                }
                if (canCollapseChord)
                {
                    ArrayList collapsed = new ArrayList(1);
                    collapsed.Add(string.Join("+", parts));
                    keysList = collapsed;
                }
            }
            long lastBeatTicks = DateTime.UtcNow.Ticks;
            for (int i = 0; i < keysList.Count; i++)
            {
                if (IsPanicStopRequested())
                {
                    return false;
                }
                if (_physicalScopeDepth > 0)
                {
                    long nowTicks = DateTime.UtcNow.Ticks;
                    if (nowTicks - lastBeatTicks >= TimeSpan.TicksPerSecond)
                    {
                        HeartbeatPhysicalScope(4500);
                        lastBeatTicks = nowTicks;
                    }
                }
                object rawItem = keysList[i];
                string rawItemStr = rawItem != null ? rawItem.ToString() : "";
                string itemStr = CanonicalizeKeyInputExpression(rawItemStr);
                if (itemStr.Length > 0)
                {
                    List<HeldKeyEntry> chordKeys;
                    ushort vk;
                    bool isExt;
                    if (TryParseKeyChord(itemStr, out chordKeys))
                    {
                        List<HeldKeyEntry> pressedModKeys = new List<HeldKeyEntry>();
                        try
                        {
                            for (int ci = 0; ci < chordKeys.Count - 1; ci++)
                            {
                                if (!IsKeyCurrentlyHeld(chordKeys[ci].Vk))
                                {
                                    PressAndTrackKey(chordKeys[ci].Vk, chordKeys[ci].IsExtended);
                                    pressedModKeys.Add(chordKeys[ci]);
                                }
                            }
                            if (pressedModKeys.Count > 0) Thread.Sleep(15);
                            HeldKeyEntry lastKey = chordKeys[chordKeys.Count - 1];
                            SendPhysicalVirtualKey(lastKey.Vk, lastKey.IsExtended);
                            Thread.Sleep(10);
                            sentCount++;
                        }
                        finally
                        {
                            for (int ri = pressedModKeys.Count - 1; ri >= 0; ri--)
                            {
                                ReleaseAndUntrackKey(pressedModKeys[ri].Vk);
                            }
                        }
                    }
                    else if (TryResolveAnyKeyToken(itemStr, out vk, out isExt))
                    {
                        SendPhysicalVirtualKey(vk, isExt);
                        sentCount++;
                    }
                    else
                    {
                        ExecutePhysicalTextWithOptionalTokens(rawItemStr, true, false);
                        sentCount++;
                    }
                }
                if (i < keysList.Count - 1 && intervalMs > 0)
                {
                    if (!SleepWithPanicCheck(intervalMs))
                    {
                        return false;
                    }
                }
            }
            return true;
        }

        private Dictionary<string, object> HandlePhysicalClick(Dictionary<string, object> p)
        {
            return ExecutePhysicalClickFromAction(p, false);
        }

        private Dictionary<string, object> ExecutePhysicalClickFromAction(Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            NormalizeActionParams(p);

            string refId = GetStepOrReqRefId(p);
            IntPtr hwnd = ResolveWindowHwnd(p);
            CachedElementEntry cachedEntry = null;
            if (refId.Length > 0 && TryResolveRefEntry(refId, hwnd, out cachedEntry) && cachedEntry != null)
            {
                if (hwnd == IntPtr.Zero && cachedEntry.WindowHwnd != IntPtr.Zero)
                {
                    hwnd = cachedEntry.WindowHwnd;
                }
            }
            if (hwnd == IntPtr.Zero && refId.Length > 0)
            {
                hwnd = ResolveHwndFromRefId(refId);
            }

            FocusTelemetryState before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(hwnd);

            bool hasExplicitHwndParam = p != null && p.ContainsKey("hwnd") && p["hwnd"] != null && p["hwnd"].ToString().Trim().Length > 0;
            if (hasExplicitHwndParam && (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)))
            {
                return BuildStructuredActionError(
                    "physical_click",
                    "INVALID_HWND",
                    "Target window hwnd is invalid or closed for physical_click.",
                    "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                    hwnd,
                    before,
                    inBatch,
                    sw);
            }

            bool confirmed = GetBoolParam(p, "confirm_foreground_intrusion", true);
            if (!confirmed)
            {
                sw.Stop();
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["action"] = "physical_click";
                errRes["error_code"] = "FOREGROUND_CONFIRMATION_REQUIRED";
                errRes["error"] = "Physical foreground input rejected: confirm_foreground_intrusion=false was explicitly passed.";
                errRes["recovery_hint"] = "Input fisico disabilitato da confirm_foreground_intrusion:false; usa pattern UIA background o imposta confirm_foreground_intrusion:true.";
                errRes["requires_confirmation"] = "confirm_foreground_intrusion";
                if (inBatch)
                {
                    errRes["method_used"] = "PhysicalInput_Rejected_NoConfirmation";
                    errRes["duration_ms"] = sw.ElapsedMilliseconds;
                    errRes["focus_stolen"] = false;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(errRes, "PhysicalInput_Rejected_NoConfirmation", sw.ElapsedMilliseconds, hwnd, before);
                }
                return errRes;
            }

            bool confirmCritical = GetBoolParam(p, "confirm_critical_action", GetBoolParam(p, "allow_critical", false));
            string wantName = GetStringParam(p, "name", "").Trim();
            if (!confirmCritical)
            {
                string candName = (cachedEntry != null && !string.IsNullOrEmpty(cachedEntry.Name)) ? cachedEntry.Name : (!string.IsNullOrEmpty(wantName) ? wantName : refId.Replace('_', ' '));
                if (IsCriticalDestructiveTarget(candName))
                {
                    sw.Stop();
                    Dictionary<string, object> safeRes = new Dictionary<string, object>();
                    safeRes["ok"] = false;
                    safeRes["action"] = "physical_click";
                    safeRes["error_code"] = "SAFE_DRAFT_BLOCKED";
                    safeRes["safe_draft_blocked"] = true;
                    safeRes["requires_confirmation"] = "confirm_critical_action";
                    safeRes["blocked_target"] = candName;
                    safeRes["error"] = "Safe Drafts by Default: critical/irreversible action '" + candName + "' blocked. Ask explicit user confirmation and retry with confirm_critical_action: true.";
                    safeRes["recovery_hint"] = "Azione critica bloccata dal guardrail: chiedi conferma esplicita all'utente e riprova con confirm_critical_action:true.";
                    if (hwnd != IntPtr.Zero) safeRes["hwnd"] = FormatHwnd(hwnd);
                    if (inBatch)
                    {
                        safeRes["method_used"] = "SafeDrafts_GuardrailBlocked";
                        safeRes["duration_ms"] = sw.ElapsedMilliseconds;
                        safeRes["focus_stolen"] = false;
                    }
                    else
                    {
                        AttachAntiHallucinationTelemetry(safeRes, "SafeDrafts_GuardrailBlocked", sw.ElapsedMilliseconds, hwnd, before);
                    }
                    return safeRes;
                }
            }

            if (!inBatch)
            {
                BeginActiveOperation(p);
            }
            try
            {
                if (IsPanicStopRequested())
                {
                    sw.Stop();
                    return BuildAbortedResponse("cu_physical_click", hwnd, before, sw.ElapsedMilliseconds);
                }

                PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(hwnd, p);

                if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                {
                    EnsureWindowRestoredIfMinimized(hwnd, "physical_click", p);
                }

                string reason = GetStringParam(p, "reason", "UIA_PATTERN_UNAVAILABLE");
                before.FocusStolenForced = true;
                before.Reason = reason;

                bool hasWinXY = p != null && p.ContainsKey("x") && p.ContainsKey("y") && p["x"] != null && p["y"] != null;
                bool hasScrXY = p != null && p.ContainsKey("screen_x") && p.ContainsKey("screen_y") && p["screen_x"] != null && p["screen_y"] != null;
                bool hasSpatialAnchor = HasSpatialAnchorOrCoordParam(p);
                bool hasSelectors = refId.Length > 0 ||
                    wantName.Length > 0 ||
                    GetStringParam(p, "automation_id", "").Trim().Length > 0 ||
                    GetStringParam(p, "control_type", "").Trim().Length > 0 ||
                    GetStringParam(p, "contains", "").Trim().Length > 0;

                int x = 0;
                int y = 0;
                bool hadWindowAtStart = (hwnd != IntPtr.Zero);
                bool hasExplicitIsScreen = p != null && p.ContainsKey("is_screen_coords") && p["is_screen_coords"] != null;
                bool defaultRel = inBatch && hadWindowAtStart && !(hasExplicitIsScreen && GetBoolParam(p, "is_screen_coords", false));
                bool rel = false;
                bool autoDetectedScreenCoords = false;

                if (hasWinXY || hasScrXY || (hasSpatialAnchor && !hasSelectors))
                {
                    if (!hasSelectors && hwnd != IntPtr.Zero)
                    {
                        bool checkScreenSpace = GetBoolParam(p, "is_screen_coords", false) || (!hasWinXY && hasScrXY);
                        Dictionary<string, object> stalePhysErr;
                        if (CheckVisualCoordinateStaleness(hwnd, p, checkScreenSpace, out stalePhysErr))
                        {
                            sw.Stop();
                            stalePhysErr["action"] = "physical_click";
                            stalePhysErr["duration_ms"] = sw.ElapsedMilliseconds;
                            return stalePhysErr;
                        }
                    }

                    int resScreenX, resScreenY, resWinX, resWinY;
                    bool resIsScreen;
                    if (TryResolveSpatialPoint(
                        p,
                        hwnd,
                        new string[] { "x" },
                        new string[] { "y" },
                        new string[] { "anchor", "position" },
                        true,
                        defaultRel,
                        int.MinValue,
                        int.MinValue,
                        out resScreenX,
                        out resScreenY,
                        out resWinX,
                        out resWinY,
                        out resIsScreen,
                        out autoDetectedScreenCoords))
                    {
                        x = resScreenX;
                        y = resScreenY;
                        rel = false;
                    }
                    else
                    {
                        x = GetIntParam(p, "x", 0);
                        y = GetIntParam(p, "y", 0);
                        rel = defaultRel;
                    }
                }
                else if (hasSelectors)
                {
                    IntPtr el = IntPtr.Zero;
                    bool releaseEl = false;
                    if (cachedEntry != null && cachedEntry.ElementPtr != IntPtr.Zero)
                    {
                        el = cachedEntry.ElementPtr;
                    }
                    else if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                    {
                        el = FindSingleElementBySelectors(hwnd, p);
                        if (el != IntPtr.Zero) releaseEl = true;
                    }

                    if (el == IntPtr.Zero)
                    {
                        string notFoundCode = refId.Length > 0 ? "STALE_REF" : "ELEMENT_NOT_FOUND";
                        string notFoundHint = refId.Length > 0
                            ? BuildStaleRefRecoveryHint(refId, hwnd)
                            : "Elemento non trovato per physical_click: esegui cu_inspect(mode:'snapshot', diff:false) o usa coordinate x,y.";
                        return BuildStructuredActionError(
                            "physical_click",
                            notFoundCode,
                            "Target element not found for physical_click.",
                            notFoundHint,
                            hwnd,
                            before,
                            inBatch,
                            sw);
                    }
                    try
                    {
                        NativeMethods.RECT elRc = UiaCom.GetElementBounds(el);
                        if (elRc.Right <= elRc.Left || elRc.Bottom <= elRc.Top)
                        {
                            return BuildStructuredActionError(
                                "physical_click",
                                "ELEMENT_BOUNDS_EMPTY",
                                "Target element has empty bounding rectangle for physical_click.",
                                "Elemento senza bounding rect valido: esegui cu_inspect(mode:'snapshot', diff:false) o verifica che sia visibile.",
                                hwnd,
                                before,
                                inBatch,
                                sw);
                        }
                        int elCt = UiaCom.GetElementControlType(el);
                        if (elCt == 50031)
                        {
                            x = ComputeSplitButtonPrimaryX(elRc);
                        }
                        else
                        {
                            x = (elRc.Left + elRc.Right) / 2;
                        }
                        y = (elRc.Top + elRc.Bottom) / 2;
                        rel = false;
                    }
                    finally
                    {
                        if (releaseEl && el != IntPtr.Zero)
                        {
                            UiaCom.SafeRelease(ref el);
                        }
                    }
                }
                else
                {
                    x = GetIntParam(p, "x", 0);
                    y = GetIntParam(p, "y", 0);
                    rel = defaultRel;
                }

                if (!hadWindowAtStart)
                {
                    rel = false;
                }

                if (hwnd == IntPtr.Zero)
                {
                    NativeMethods.POINT ptHit = new NativeMethods.POINT();
                    ptHit.X = x;
                    ptHit.Y = y;
                    IntPtr hitWin = NativeMethods.WindowFromPoint(ptHit);
                    if (hitWin != IntPtr.Zero)
                    {
                        IntPtr rootWin = NativeMethods.GetAncestor(hitWin, NativeMethods.GA_ROOT);
                        if (rootWin != IntPtr.Zero && NativeMethods.IsWindow(rootWin))
                        {
                            hwnd = rootWin;
                        }
                        else if (NativeMethods.IsWindow(hitWin))
                        {
                            hwnd = hitWin;
                        }
                    }
                    physSnap.TargetHwnd = hwnd;
                    if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                    {
                        physSnap.HwndInsertAfter = NativeMethods.GetWindow(hwnd, NativeMethods.GW_HWNDPREV);
                    }
                    if (hwnd != IntPtr.Zero && !inBatch)
                    {
                        IntPtr savedFg = before != null ? before.ForegroundHwnd : IntPtr.Zero;
                        string savedFgSummary = before != null ? before.ForegroundSummary : "";
                        bool savedFocusStolen = before != null ? before.FocusStolenForced : true;
                        string savedReason = before != null ? before.Reason : reason;
                        before = CaptureTelemetryState(hwnd);
                        if (savedFg != IntPtr.Zero) before.ForegroundHwnd = savedFg;
                        if (!string.IsNullOrEmpty(savedFgSummary)) before.ForegroundSummary = savedFgSummary;
                        before.FocusStolenForced = savedFocusStolen;
                        if (!string.IsNullOrEmpty(savedReason)) before.Reason = savedReason;
                    }
                }

                if (_physicalScopeDepth > 0 && _outerPhysicalSnapshot != null && hwnd != IntPtr.Zero)
                {
                    TrackPhysicalTargetWindow(_outerPhysicalSnapshot, hwnd, physSnap.WasIconic);
                }

                string button = NormalizeMouseButtonName(GetStringParam(p, "button", "left"));
                int holdMs = Math.Max(0, Math.Min(5000, GetIntParam(p, "hold_ms", 0)));
                int pressDelayMs = Math.Max(0, Math.Min(1000, GetIntParam(p, "press_delay_ms", 20)));
                bool explicitKeepPopupTrue = p != null &&
                    p.ContainsKey("keep_popup_open") &&
                    p["keep_popup_open"] != null &&
                    !GetBoolParam(p, "_keep_popup_inherited", false) &&
                    GetBoolParam(p, "keep_popup_open", false);
                bool defaultDetectPopup = !inBatch || button == "right" || explicitKeepPopupTrue;
                bool detectPopup = GetBoolParam(p, "detect_popup", defaultDetectPopup);
                bool keepPopupOpen = GetBoolParam(p, "keep_popup_open", true);
                List<HeldKeyEntry> modSpecs;
                List<string> modLabels;
                bool hasModifiers = TryParseModifiersParam(p, out modSpecs, out modLabels);
                if (hasModifiers && reason == "UIA_PATTERN_UNAVAILABLE" && (p == null || !p.ContainsKey("reason") || p["reason"] == null))
                {
                    reason = "MODIFIER_MOUSE_COMBO";
                    before.Reason = reason;
                }

                ArrayList postKeys = AsArrayList(p != null && p.ContainsKey("post_keys") ? p["post_keys"] : null);
                int postInitialDelayMs = Math.Max(0, Math.Min(5000, GetIntParam(p, "post_key_initial_delay_ms", 120)));
                int postIntervalMs = Math.Max(0, Math.Min(2000, GetIntParam(p, "post_key_interval_ms", 35)));
                bool hasPostEsc = ContainsPhysicalEscToken(null, postKeys, false);

                bool useCrossPidPopup = IsShellWindow(hwnd) || IsTransientMenuOrPopupWindow(hwnd) || button == "right";
                uint targetPid = 0;
                List<Dictionary<string, object>> beforeWindows = null;
                if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                {
                    NativeMethods.GetWindowThreadProcessId(hwnd, out targetPid);
                    if (targetPid > 0 && p != null)
                    {
                        p["_fallback_pid"] = (int)targetPid;
                    }
                }
                if (detectPopup)
                {
                    if (useCrossPidPopup)
                    {
                        beforeWindows = GetVisibleTopLevelWindowsAll(true);
                    }
                    else if (targetPid > 0)
                    {
                        beforeWindows = GetVisibleTopLevelWindowsByPid((int)targetPid);
                    }
                }

                if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
                {
                    sw.Stop();
                    return BuildAbortedResponse("cu_physical_click", hwnd, before, sw.ElapsedMilliseconds);
                }

                bool guardFailed = false;
                bool aborted = false;
                string fgActualDiag = "";
                string winAtPointDiag = "";
                string dismissedPopupHwnd = null;
                int postKeysSent = 0;

                IDisposable lockScope = null;
                bool ownsScope = (_physicalScopeDepth == 0);
                if (ownsScope)
                {
                    lockScope = InputLockGuard.EnterScope(4500);
                }
                else
                {
                    TrackPhysicalTargetWindow(_outerPhysicalSnapshot, hwnd, physSnap.WasIconic);
                    HeartbeatPhysicalScope(4500);
                }
                _physicalScopeDepth++;
                bool snapshotHandled = false;
                try
                {
                    if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                    {
                        if (rel)
                        {
                            NativeMethods.RECT rc;
                            NativeMethods.GetWindowRect(hwnd, out rc);
                            x += rc.Left;
                            y += rc.Top;
                        }
                        ClampToVirtualDesktop(x, y, out x, out y);
                        AcquireForegroundReliable(hwnd);
                        EnsureWindowVisibleAtPoint(hwnd, x, y);
                    }
                    else
                    {
                        ClampToVirtualDesktop(x, y, out x, out y);
                    }

                    if (!VerifyPreSendInputGuard(hwnd, true, x, y, out fgActualDiag, out winAtPointDiag))
                    {
                        guardFailed = true;
                    }
                    else
                    {
                        DismissSamePidLightDismissPopupsIfNeeded(hwnd, p, out dismissedPopupHwnd);
                        List<HeldKeyEntry> pressedMods = null;
                        try
                        {
                            PressStepModifiers(modSpecs, out pressedMods);
                            if (pressedMods != null && pressedMods.Count > 0 && pressDelayMs > 0)
                            {
                                Thread.Sleep(pressDelayMs);
                            }
                            if (!ExecutePhysicalMouseClick(x, y, button, holdMs))
                            {
                                aborted = true;
                            }
                            else if (button == "right")
                            {
                                Thread.Sleep(25);
                            }
                        }
                        finally
                        {
                            if (pressedMods != null && pressedMods.Count > 0)
                            {
                                ReleaseStepModifiers(pressedMods);
                            }
                        }

                        if (!aborted && postKeys != null && postKeys.Count > 0)
                        {
                            if (postInitialDelayMs > 0 && !SleepWithPanicCheck(postInitialDelayMs))
                            {
                                aborted = true;
                            }
                            if (!aborted)
                            {
                                if (hasPostEsc) SetSuppressionEscHook(true);
                                try
                                {
                                    if (!ExecutePhysicalKeyList(postKeys, postIntervalMs, out postKeysSent))
                                    {
                                        aborted = true;
                                    }
                                }
                                finally
                                {
                                    if (hasPostEsc)
                                    {
                                        Thread.Sleep(25);
                                        SetSuppressionEscHook(false);
                                    }
                                }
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
                        if (lockScope != null)
                        {
                            try { lockScope.Dispose(); } catch { }
                        }
                        if (aborted || guardFailed || !detectPopup)
                        {
                            RestorePhysicalSnapshot(physSnap, false);
                            snapshotHandled = true;
                        }
                    }
                }

                try
                {
                    if (aborted)
                    {
                        sw.Stop();
                        return BuildAbortedResponse("cu_physical_click", hwnd, before, sw.ElapsedMilliseconds);
                    }

                    if (guardFailed)
                    {
                        sw.Stop();
                        return BuildForegroundGuardFailureResponse("physical_click", hwnd, inBatch, sw.ElapsedMilliseconds, before, fgActualDiag, winAtPointDiag);
                    }

                    List<Dictionary<string, object>> spawnedWindows = null;
                    if (detectPopup && (useCrossPidPopup || targetPid > 0))
                    {
                        Thread.Sleep(70);
                        List<Dictionary<string, object>> afterWindows = useCrossPidPopup
                            ? GetVisibleTopLevelWindowsAll(true)
                            : GetVisibleTopLevelWindowsByPid((int)targetPid);
                        spawnedWindows = ComputeSpawnedWindows(beforeWindows, afterWindows, hwnd);
                        if (useCrossPidPopup && (spawnedWindows == null || spawnedWindows.Count == 0))
                        {
                            for (int retry = 0; retry < 2; retry++)
                            {
                                Thread.Sleep(90);
                                afterWindows = GetVisibleTopLevelWindowsAll(true);
                                spawnedWindows = ComputeSpawnedWindows(beforeWindows, afterWindows, hwnd);
                                if (spawnedWindows != null && spawnedWindows.Count > 0)
                                {
                                    break;
                                }
                            }
                        }
                    }

                    bool popupAlive = keepPopupOpen && HasRealPopupWindow(spawnedWindows);
                    if (ownsScope && !snapshotHandled)
                    {
                        RestorePhysicalSnapshot(physSnap, popupAlive);
                        snapshotHandled = true;
                    }

                    bool snapshotAfter = !inBatch && GetBoolParam(p, "snapshot_after", false);
                    Dictionary<string, object> snapAfterRes = null;
                    Dictionary<string, object> popupSnapRes = null;
                    if (snapshotAfter && spawnedWindows != null && spawnedWindows.Count > 0)
                    {
                        IntPtr newestPopupHwnd = SelectNewestPopupHwnd(spawnedWindows);
                        if (newestPopupHwnd != IntPtr.Zero)
                        {
                            popupSnapRes = BuildPopupSnapshotResult(newestPopupHwnd, p);
                        }
                    }
                    if (snapshotAfter)
                    {
                        if (HasPopulatedPopupNodes(popupSnapRes))
                        {
                            snapAfterRes = BuildPopupRedirectedSnapshotAfterSummary(hwnd, popupSnapRes);
                        }
                        else if (hwnd != IntPtr.Zero)
                        {
                            snapAfterRes = BuildSnapshotAfterResult(p, hwnd, refId);
                        }
                    }

                    sw.Stop();
                    Dictionary<string, object> res = new Dictionary<string, object>();
                    res["ok"] = true;
                    res["action"] = "physical_click";
                    res["physical_input_used"] = true;
                    if (hwnd != IntPtr.Zero)
                    {
                        res["hwnd"] = FormatHwnd(hwnd);
                    }
                    if (refId.Length > 0)
                    {
                        res["ref_id"] = refId;
                    }
                    if (button != "left")
                    {
                        res["button"] = button;
                    }
                    if (holdMs > 0)
                    {
                        res["hold_ms"] = holdMs;
                    }
                    if (hasModifiers && modLabels.Count > 0)
                    {
                        res["modifiers"] = modLabels;
                    }
                    res["screen_x"] = x;
                    res["screen_y"] = y;
                    res["reason"] = reason;
                    if (autoDetectedScreenCoords)
                    {
                        res["auto_detected_screen_coords"] = true;
                    }
                    if (!string.IsNullOrEmpty(dismissedPopupHwnd))
                    {
                        res["dismissed_transient_popup"] = dismissedPopupHwnd;
                    }
                    if (popupAlive)
                    {
                        res["z_order_restore_skipped_for_popup"] = true;
                    }
                    if (postKeysSent > 0)
                    {
                        res["post_keys_sent"] = postKeysSent;
                    }
                    if (spawnedWindows != null && spawnedWindows.Count > 0)
                    {
                        res["spawned_windows"] = spawnedWindows;
                    }
                    if (snapAfterRes != null)
                    {
                        res["snapshot_after"] = snapAfterRes;
                    }
                    if (popupSnapRes != null)
                    {
                        res["popup_snapshot"] = popupSnapRes;
                    }
                    string clickMethod = postKeysSent > 0
                        ? "Physical_SendInput_MouseAndKeys"
                        : (hasModifiers ? "Physical_SendInput_ModifierClick" : "Physical_SendInput_Mouse");
                    if (inBatch)
                    {
                        res["method_used"] = clickMethod;
                        res["duration_ms"] = sw.ElapsedMilliseconds;
                        res["focus_stolen"] = true;
                    }
                    else
                    {
                        AttachAntiHallucinationTelemetry(res, clickMethod, sw.ElapsedMilliseconds, hwnd, before);
                    }
                    return res;
                }
                finally
                {
                    if (ownsScope && !snapshotHandled)
                    {
                        RestorePhysicalSnapshot(physSnap, false);
                    }
                }
            }
            finally
            {
                if (!inBatch)
                {
                    EndActiveOperation();
                }
            }
        }

        private Dictionary<string, object> HandlePhysicalType(Dictionary<string, object> p)
        {
            return ExecutePhysicalTypeFromAction(p, false);
        }

        private Dictionary<string, object> ExecutePhysicalTypeFromAction(Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            NormalizeActionParams(p);

            string refId = GetStepOrReqRefId(p);
            IntPtr hwnd = ResolveWindowHwnd(p);
            CachedElementEntry cachedEntry = null;
            if (refId.Length > 0 && TryResolveRefEntry(refId, hwnd, out cachedEntry) && cachedEntry != null)
            {
                if (hwnd == IntPtr.Zero && cachedEntry.WindowHwnd != IntPtr.Zero)
                {
                    hwnd = cachedEntry.WindowHwnd;
                }
            }
            if (hwnd == IntPtr.Zero && refId.Length > 0)
            {
                hwnd = ResolveHwndFromRefId(refId);
            }

            FocusTelemetryState before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(hwnd);

            bool hasExplicitTypeHwnd = p != null && p.ContainsKey("hwnd") && p["hwnd"] != null && p["hwnd"].ToString().Trim().Length > 0;
            if (hasExplicitTypeHwnd && (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)))
            {
                return BuildStructuredActionError(
                    "physical_type",
                    "INVALID_HWND",
                    "Target window hwnd is invalid or closed for physical_type.",
                    "Finestra non piu valida/chiusa: esegui cu_observe per ottenere l'hwnd aggiornato.",
                    hwnd,
                    before,
                    inBatch,
                    sw);
            }

            bool confirmed = GetBoolParam(p, "confirm_foreground_intrusion", true);
            if (!confirmed)
            {
                sw.Stop();
                Dictionary<string, object> errRes = new Dictionary<string, object>();
                errRes["ok"] = false;
                errRes["action"] = "physical_type";
                errRes["error_code"] = "FOREGROUND_CONFIRMATION_REQUIRED";
                errRes["error"] = "Physical foreground input rejected: confirm_foreground_intrusion=false was explicitly passed.";
                errRes["recovery_hint"] = "Input fisico disabilitato da confirm_foreground_intrusion:false; usa pattern UIA background o imposta confirm_foreground_intrusion:true.";
                errRes["requires_confirmation"] = "confirm_foreground_intrusion";
                if (inBatch)
                {
                    errRes["method_used"] = "PhysicalInput_Rejected_NoConfirmation";
                    errRes["duration_ms"] = sw.ElapsedMilliseconds;
                    errRes["focus_stolen"] = false;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(errRes, "PhysicalInput_Rejected_NoConfirmation", sw.ElapsedMilliseconds, hwnd, before);
                }
                return errRes;
            }

            if (!inBatch)
            {
                BeginActiveOperation(p);
            }
            try
            {
                if (IsPanicStopRequested())
                {
                    sw.Stop();
                    return BuildAbortedResponse("cu_physical_type", hwnd, before, sw.ElapsedMilliseconds);
                }

                PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(hwnd, p);

                bool ptAutoUnminimized = false;
                if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                {
                    ptAutoUnminimized = EnsureWindowRestoredIfMinimized(hwnd, "physical_type", p);
                }
                ActionPreState physTypePreState = CaptureRichActionPreState(hwnd, IntPtr.Zero, "physical_type", p);

                string reason = GetStringParam(p, "reason", "UIA_PATTERN_UNAVAILABLE");
                before.FocusStolenForced = true;
                before.Reason = reason;

                string text = GetStringParam(p, "text", GetStringParam(p, "value", ""));
                ArrayList keysList = AsArrayList(p != null && p.ContainsKey("keys") ? p["keys"] : null);
                bool parseTokens = GetBoolParam(p, "parse_tokens", GetBoolParam(p, "parse_special_keys", false));
                int keyIntervalMs = Math.Max(0, Math.Min(2000, GetIntParam(p, "key_interval_ms", 15)));
                bool pressEnter = GetBoolParam(p, "press_enter", false);
                bool hasEsc = ContainsPhysicalEscToken(text, keysList, parseTokens);
                bool isAltF4Close = (!inBatch && hwnd != IntPtr.Zero && IsCloseIntentAction("physical_type", p, "", ""));
                List<Dictionary<string, object>> beforeClosePidWins = null;
                if (isAltF4Close)
                {
                    uint kPid = 0;
                    NativeMethods.GetWindowThreadProcessId(hwnd, out kPid);
                    if (kPid > 0) beforeClosePidWins = GetVisibleTopLevelWindowsByPid((int)kPid);
                }

                if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
                {
                    sw.Stop();
                    return BuildAbortedResponse("cu_physical_type", hwnd, before, sw.ElapsedMilliseconds);
                }

                bool guardFailed = false;
                bool aborted = false;
                string guardFgDiag = "";
                string guardHitDiag = "";
                int keysSent = 0;

                IDisposable lockScope = null;
                bool ownsScope = (_physicalScopeDepth == 0);
                if (ownsScope)
                {
                    lockScope = InputLockGuard.EnterScope(4500);
                }
                else
                {
                    TrackPhysicalTargetWindow(_outerPhysicalSnapshot, hwnd, physSnap.WasIconic);
                    HeartbeatPhysicalScope(4500);
                }
                _physicalScopeDepth++;
                try
                {
                    if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                    {
                        AcquireForegroundReliable(hwnd);
                    }

                    bool hasSelectors = refId.Length > 0 ||
                        GetStringParam(p, "name", "").Trim().Length > 0 ||
                        GetStringParam(p, "automation_id", "").Trim().Length > 0 ||
                        GetStringParam(p, "control_type", "").Trim().Length > 0 ||
                        GetStringParam(p, "contains", "").Trim().Length > 0;
                    if (hasSelectors && GetBoolParam(p, "focus_element", true))
                    {
                        IntPtr el = IntPtr.Zero;
                        bool releaseEl = false;
                        if (cachedEntry != null && cachedEntry.ElementPtr != IntPtr.Zero)
                        {
                            el = cachedEntry.ElementPtr;
                        }
                        else if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                        {
                            el = FindSingleElementBySelectors(hwnd, p);
                            if (el != IntPtr.Zero) releaseEl = true;
                        }
                        if (el != IntPtr.Zero)
                        {
                            try
                            {
                                NativeMethods.RECT elRc = UiaCom.GetElementBounds(el);
                                if (elRc.Right > elRc.Left && elRc.Bottom > elRc.Top)
                                {
                                    int elCx = (elRc.Left + elRc.Right) / 2;
                                    int elCy = (elRc.Top + elRc.Bottom) / 2;
                                    ClampToVirtualDesktop(elCx, elCy, out elCx, out elCy);
                                    if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                                    {
                                        EnsureWindowVisibleAtPoint(hwnd, elCx, elCy);
                                    }
                                    if (!VerifyPreSendInputGuard(hwnd, true, elCx, elCy, out guardFgDiag, out guardHitDiag))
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
                            finally
                            {
                                if (releaseEl)
                                {
                                    UiaCom.SafeRelease(ref el);
                                }
                            }
                        }
                    }

                    if (!guardFailed && !VerifyPreSendInputGuard(hwnd, false, 0, 0, out guardFgDiag, out guardHitDiag))
                    {
                        guardFailed = true;
                    }

                    List<HeldKeyEntry> modSpecsType;
                    List<string> modLabelsType;
                    bool hasModifiersType = TryParseModifiersParam(p, out modSpecsType, out modLabelsType);
                    List<HeldKeyEntry> pressedTypeMods = null;

                    if (!guardFailed)
                    {
                        if (hasEsc) SetSuppressionEscHook(true);
                        try
                        {
                            if (hasModifiersType)
                            {
                                PressStepModifiers(modSpecsType, out pressedTypeMods);
                                if (pressedTypeMods != null && pressedTypeMods.Count > 0) Thread.Sleep(15);
                            }
                            if (!string.IsNullOrEmpty(text))
                            {
                                ushort singleVk;
                                bool singleExt;
                                if (hasModifiersType && text.Length == 1 && TryResolveAnyKeyToken(text, out singleVk, out singleExt))
                                {
                                    SendPhysicalVirtualKey(singleVk, singleExt);
                                }
                                else
                                {
                                    ExecutePhysicalTextWithOptionalTokens(text, parseTokens, false);
                                }
                                if (inBatch && !string.IsNullOrEmpty(text))
                                {
                                    int settleMs = Math.Min(120, Math.Max(30, text.Length * 4));
                                    Thread.Sleep(settleMs);
                                }
                            }
                            if (keysList != null && keysList.Count > 0)
                            {
                                if (!ExecutePhysicalKeyList(keysList, keyIntervalMs, out keysSent))
                                {
                                    aborted = true;
                                }
                            }
                            if (!aborted && pressEnter)
                            {
                                SendPhysicalVirtualKey(NativeMethods.VK_RETURN, false);
                            }
                        }
                        finally
                        {
                            if (pressedTypeMods != null && pressedTypeMods.Count > 0)
                            {
                                try { ReleaseStepModifiers(pressedTypeMods); } catch { }
                            }
                            if (hasEsc)
                            {
                                Thread.Sleep(25);
                                SetSuppressionEscHook(false);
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

                if (aborted)
                {
                    sw.Stop();
                    return BuildAbortedResponse("cu_physical_type", hwnd, before, sw.ElapsedMilliseconds);
                }

                if (guardFailed)
                {
                    sw.Stop();
                    return BuildForegroundGuardFailureResponse("physical_type", hwnd, inBatch, sw.ElapsedMilliseconds, before, guardFgDiag, guardHitDiag);
                }

                bool snapshotAfter = !inBatch && GetBoolParam(p, "snapshot_after", false);
                Dictionary<string, object> snapAfterRes = null;
                if (snapshotAfter && hwnd != IntPtr.Zero)
                {
                    snapAfterRes = BuildSnapshotAfterResult(p, hwnd, refId);
                }

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["action"] = "physical_type";
                res["physical_input_used"] = true;
                if (hwnd != IntPtr.Zero)
                {
                    res["hwnd"] = FormatHwnd(hwnd);
                }
                if (refId.Length > 0)
                {
                    res["ref_id"] = refId;
                }
                res["typed_length"] = text.Length;
                if (keysSent > 0)
                {
                    res["keys_sent"] = keysSent;
                }
                res["reason"] = reason;
                if (snapAfterRes != null)
                {
                    res["snapshot_after"] = snapAfterRes;
                }
                if (isAltF4Close && hwnd != IntPtr.Zero)
                {
                    EnrichPostCloseSituation(res, hwnd, beforeClosePidWins, p);
                }
                else if (inBatch && hwnd != IntPtr.Zero && IsCloseIntentAction("physical_type", p, "", ""))
                {
                    for (int bp = 0; bp < 6; bp++)
                    {
                        if (!NativeMethods.IsWindow(hwnd) || !NativeMethods.IsWindowVisible(hwnd))
                        {
                            break;
                        }
                        Thread.Sleep(20);
                    }
                    if (NativeMethods.IsWindow(hwnd) && NativeMethods.IsWindowVisible(hwnd))
                    {
                        EnrichCloseVerificationGuards(res, hwnd, null);
                    }
                    else
                    {
                        res["window_closed"] = true;
                    }
                }
                if (ptAutoUnminimized)
                {
                    res["auto_unminimized"] = true;
                }
                if (!inBatch && physTypePreState != null)
                {
                    AttachEgressStateDelta(res, physTypePreState, hwnd, IntPtr.Zero, "physical_type", text);
                    EvaluatePendingAndCoachGuards(res, physTypePreState, null, hwnd, "physical_type", p, text, false, false);
                }
                else if (inBatch && physTypePreState != null)
                {
                    EvaluatePendingAndCoachGuards(res, physTypePreState, null, hwnd, "physical_type", p, text, false, false);
                }
                if (inBatch)
                {
                    res["method_used"] = "Physical_SendInput_Keyboard";
                    res["duration_ms"] = sw.ElapsedMilliseconds;
                    res["focus_stolen"] = true;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(res, "Physical_SendInput_Keyboard", sw.ElapsedMilliseconds, hwnd, before);
                }
                return res;
            }
            finally
            {
                if (!inBatch)
                {
                    EndActiveOperation();
                }
            }
        }

        private bool TryResolvePrimitivePointScreenCoords(
            Dictionary<string, object> p,
            IntPtr hwnd,
            bool inBatch,
            out bool hasPoint,
            out int screenX,
            out int screenY,
            out bool autoDetectedScreenCoords)
        {
            hasPoint = false;
            screenX = 0;
            screenY = 0;
            autoDetectedScreenCoords = false;
            if (p == null) return false;

            if (HasSpatialAnchorOrCoordParam(p))
            {
                int resWinX, resWinY;
                bool resIsScreen;
                if (TryResolveSpatialPoint(
                    p,
                    hwnd,
                    new string[] { "x" },
                    new string[] { "y" },
                    new string[] { "anchor", "position" },
                    true,
                    true,
                    int.MinValue,
                    int.MinValue,
                    out screenX,
                    out screenY,
                    out resWinX,
                    out resWinY,
                    out resIsScreen,
                    out autoDetectedScreenCoords))
                {
                    hasPoint = true;
                    return true;
                }
            }

            string refId = GetStepOrReqRefId(p);
            bool hasSelectors = refId.Length > 0 ||
                GetStringParam(p, "name", "").Trim().Length > 0 ||
                GetStringParam(p, "automation_id", "").Trim().Length > 0 ||
                GetStringParam(p, "control_type", "").Trim().Length > 0 ||
                GetStringParam(p, "contains", "").Trim().Length > 0;
            if (hasSelectors)
            {
                IntPtr el = IntPtr.Zero;
                bool releaseEl = false;
                CachedElementEntry cachedEntry = null;
                if (refId.Length > 0 && TryResolveRefEntry(refId, hwnd, out cachedEntry) && cachedEntry != null && cachedEntry.ElementPtr != IntPtr.Zero)
                {
                    el = cachedEntry.ElementPtr;
                }
                else if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                {
                    el = FindSingleElementBySelectors(hwnd, p);
                    if (el != IntPtr.Zero) releaseEl = true;
                }
                if (el != IntPtr.Zero)
                {
                    try
                    {
                        NativeMethods.RECT elRc = UiaCom.GetElementBounds(el);
                        if (elRc.Right > elRc.Left && elRc.Bottom > elRc.Top)
                        {
                            screenX = (elRc.Left + elRc.Right) / 2;
                            screenY = (elRc.Top + elRc.Bottom) / 2;
                            hasPoint = true;
                            return true;
                        }
                    }
                    finally
                    {
                        if (releaseEl) UiaCom.SafeRelease(ref el);
                    }
                }
            }
            return false;
        }

        private static List<HeldKeyEntry> CollectPrimitiveKeyEntries(Dictionary<string, object> p)
        {
            List<HeldKeyEntry> list = new List<HeldKeyEntry>();
            if (p == null) return list;

            string singleKey = GetStringParam(p, "key", "").Trim();
            if (singleKey.Length > 0)
            {
                ushort vk;
                bool ext;
                if (!TryResolveAnyKeyToken(singleKey, out vk, out ext))
                {
                    throw new ArgumentException("Unknown key token: '" + singleKey + "'.");
                }
                HeldKeyEntry hk = new HeldKeyEntry();
                hk.Vk = vk;
                hk.IsExtended = ext;
                list.Add(hk);
            }

            ArrayList keysList = AsArrayList(p.ContainsKey("keys") ? p["keys"] : null);
            if (keysList != null)
            {
                for (int i = 0; i < keysList.Count; i++)
                {
                    if (keysList[i] == null) continue;
                    string tok = keysList[i].ToString().Trim();
                    if (tok.Length == 0) continue;
                    ushort vk;
                    bool ext;
                    if (!TryResolveAnyKeyToken(tok, out vk, out ext))
                    {
                        throw new ArgumentException("Unknown key token in keys: '" + tok + "'.");
                    }
                    HeldKeyEntry hk = new HeldKeyEntry();
                    hk.Vk = vk;
                    hk.IsExtended = ext;
                    list.Add(hk);
                }
            }

            List<HeldKeyEntry> modSpecs;
            List<string> modLabels;
            if (TryParseModifiersParam(p, out modSpecs, out modLabels))
            {
                for (int i = 0; i < modSpecs.Count; i++)
                {
                    list.Add(modSpecs[i]);
                }
            }

            return list;
        }

        private Dictionary<string, object> ExecutePhysicalInputPrimitive(string action, Dictionary<string, object> p, bool inBatch)
        {
            Stopwatch sw = Stopwatch.StartNew();
            NormalizeActionParams(p);

            string refId = GetStepOrReqRefId(p);
            IntPtr hwnd = ResolveWindowHwnd(p);
            if (hwnd == IntPtr.Zero && refId.Length > 0)
            {
                hwnd = ResolveHwndFromRefId(refId);
            }
            FocusTelemetryState before = inBatch ? CaptureFastBatchStepState() : CaptureTelemetryState(hwnd);

            if ((action == "key_down" || action == "mouse_down") && !inBatch)
            {
                sw.Stop();
                Dictionary<string, object> rejectRes = new Dictionary<string, object>();
                rejectRes["ok"] = false;
                rejectRes["action"] = action;
                rejectRes["error_code"] = "BATCH_REQUIRED_FOR_HOLD";
                rejectRes["error"] = "Action '" + action + "' must be used inside cu_run (with atomic_physical: true or grouped physical steps) so held keys/buttons are guaranteed released at batch end.";
                rejectRes["recovery_hint"] = "Esegui key_down/mouse_down dentro cu_run(steps:[...]) con atomic_physical:true.";
                AttachAntiHallucinationTelemetry(rejectRes, "Validation_BatchRequiredForHold", sw.ElapsedMilliseconds, hwnd, before);
                return rejectRes;
            }

            if (!inBatch)
            {
                BeginActiveOperation(p);
            }
            try
            {
                if (IsPanicStopRequested())
                {
                    sw.Stop();
                    return BuildAbortedResponse(action, hwnd, before, sw.ElapsedMilliseconds);
                }

                PhysicalInteractionSnapshot physSnap = CapturePhysicalSnapshot(hwnd, p);
                if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                {
                    EnsureWindowRestoredIfMinimized(hwnd, action, p);
                }

                string reason = GetStringParam(p, "reason", "MODIFIER_MOUSE_COMBO");
                before.FocusStolenForced = true;
                before.Reason = reason;

                if (_physicalScopeDepth == 0 && !WaitForUserMicroIdle(400, 1800))
                {
                    sw.Stop();
                    return BuildAbortedResponse(action, hwnd, before, sw.ElapsedMilliseconds);
                }

                bool guardFailed = false;
                bool aborted = false;
                string fgActualDiag = "";
                string winAtPointDiag = "";
                string methodUsed = "Physical_SendInput_" + action;
                int screenX = 0;
                int screenY = 0;
                bool hasPoint = false;
                bool autoDetectedScreenCoords = false;
                int affectedCount = 0;
                string buttonUsed = null;
                string dismissedPopupHwnd = null;

                IDisposable lockScope = null;
                bool ownsScope = (_physicalScopeDepth == 0);
                if (ownsScope)
                {
                    lockScope = InputLockGuard.EnterScope(4500);
                }
                else
                {
                    TrackPhysicalTargetWindow(_outerPhysicalSnapshot, hwnd, physSnap.WasIconic);
                    HeartbeatPhysicalScope(4500);
                }
                _physicalScopeDepth++;
                try
                {
                    if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                    {
                        AcquireForegroundReliable(hwnd);
                    }

                    if (action == "key_down")
                    {
                        List<HeldKeyEntry> toPress = CollectPrimitiveKeyEntries(p);
                        if (toPress.Count == 0)
                        {
                            throw new ArgumentException("Action 'key_down' requires 'key', 'keys', or 'modifiers'.");
                        }
                        if (!VerifyPreSendInputGuard(hwnd, false, 0, 0, out fgActualDiag, out winAtPointDiag))
                        {
                            guardFailed = true;
                        }
                        else
                        {
                            for (int i = 0; i < toPress.Count; i++)
                            {
                                PressAndTrackKey(toPress[i].Vk, toPress[i].IsExtended);
                                affectedCount++;
                            }
                            methodUsed = "Physical_SendInput_KeyDown";
                        }
                    }
                    else if (action == "key_up")
                    {
                        List<HeldKeyEntry> toRelease = CollectPrimitiveKeyEntries(p);
                        if (toRelease.Count == 0)
                        {
                            List<HeldKeyEntry> heldCopy;
                            lock (_heldInputLock)
                            {
                                heldCopy = new List<HeldKeyEntry>(_heldPhysicalKeys);
                            }
                            for (int i = heldCopy.Count - 1; i >= 0; i--)
                            {
                                ReleaseAndUntrackKey(heldCopy[i].Vk);
                                affectedCount++;
                            }
                        }
                        else
                        {
                            for (int i = toRelease.Count - 1; i >= 0; i--)
                            {
                                ReleaseAndUntrackKey(toRelease[i].Vk);
                                affectedCount++;
                            }
                        }
                        methodUsed = "Physical_SendInput_KeyUp";
                    }
                    else if (action == "mouse_move")
                    {
                        if (!TryResolvePrimitivePointScreenCoords(p, hwnd, inBatch, out hasPoint, out screenX, out screenY, out autoDetectedScreenCoords) || !hasPoint)
                        {
                            throw new ArgumentException("Action 'mouse_move' requires (x, y) or target ref_id.");
                        }
                        ClampToVirtualDesktop(screenX, screenY, out screenX, out screenY);
                        if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                        {
                            EnsureWindowVisibleAtPoint(hwnd, screenX, screenY);
                        }
                        if (!VerifyPreSendInputGuard(hwnd, true, screenX, screenY, out fgActualDiag, out winAtPointDiag))
                        {
                            guardFailed = true;
                        }
                        else
                        {
                            int steps = Math.Max(1, Math.Min(100, GetIntParam(p, "steps", 1)));
                            int stepDelayMs = Math.Max(0, Math.Min(100, GetIntParam(p, "step_delay_ms", 6)));
                            if (steps <= 1)
                            {
                                SendPhysicalMouseMove(screenX, screenY);
                            }
                            else
                            {
                                NativeMethods.POINT curPt;
                                if (!NativeMethods.GetCursorPos(out curPt))
                                {
                                    curPt.X = screenX;
                                    curPt.Y = screenY;
                                }
                                long lastBeatTicks = DateTime.UtcNow.Ticks;
                                for (int s = 1; s <= steps; s++)
                                {
                                    if (IsPanicStopRequested())
                                    {
                                        aborted = true;
                                        break;
                                    }
                                    long nowTicks = DateTime.UtcNow.Ticks;
                                    if (nowTicks - lastBeatTicks >= 500L * TimeSpan.TicksPerMillisecond)
                                    {
                                        HeartbeatPhysicalScope(4500);
                                        lastBeatTicks = nowTicks;
                                    }
                                    int mx = curPt.X + ((screenX - curPt.X) * s) / steps;
                                    int my = curPt.Y + ((screenY - curPt.Y) * s) / steps;
                                    SendPhysicalMouseMove(mx, my);
                                    if (stepDelayMs > 0) Thread.Sleep(stepDelayMs);
                                }
                            }
                            methodUsed = "Physical_SendInput_MouseMove";
                        }
                    }
                    else if (action == "mouse_down")
                    {
                        TryResolvePrimitivePointScreenCoords(p, hwnd, inBatch, out hasPoint, out screenX, out screenY, out autoDetectedScreenCoords);
                        if (hasPoint)
                        {
                            ClampToVirtualDesktop(screenX, screenY, out screenX, out screenY);
                            if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
                            {
                                EnsureWindowVisibleAtPoint(hwnd, screenX, screenY);
                            }
                            if (!VerifyPreSendInputGuard(hwnd, true, screenX, screenY, out fgActualDiag, out winAtPointDiag))
                            {
                                guardFailed = true;
                            }
                        }
                        else if (!VerifyPreSendInputGuard(hwnd, false, 0, 0, out fgActualDiag, out winAtPointDiag))
                        {
                            guardFailed = true;
                        }

                        if (!guardFailed)
                        {
                            DismissSamePidLightDismissPopupsIfNeeded(hwnd, p, out dismissedPopupHwnd);
                            if (hasPoint)
                            {
                                SendPhysicalMouseMove(screenX, screenY);
                            }
                            List<HeldKeyEntry> modSpecs;
                            List<string> modLabels;
                            if (TryParseModifiersParam(p, out modSpecs, out modLabels))
                            {
                                for (int mi = 0; mi < modSpecs.Count; mi++)
                                {
                                    if (!IsKeyCurrentlyHeld(modSpecs[mi].Vk))
                                    {
                                        PressAndTrackKey(modSpecs[mi].Vk, modSpecs[mi].IsExtended);
                                    }
                                }
                                Thread.Sleep(15);
                            }
                            buttonUsed = NormalizeMouseButtonName(GetStringParam(p, "button", "left"));
                            if (buttonUsed == "double") buttonUsed = "left";
                            PressAndTrackMouseButton(buttonUsed);
                            affectedCount = 1;
                            methodUsed = "Physical_SendInput_MouseDown";
                        }
                    }
                    else if (action == "mouse_up")
                    {
                        TryResolvePrimitivePointScreenCoords(p, hwnd, inBatch, out hasPoint, out screenX, out screenY, out autoDetectedScreenCoords);
                        if (hasPoint)
                        {
                            ClampToVirtualDesktop(screenX, screenY, out screenX, out screenY);
                            SendPhysicalMouseMove(screenX, screenY);
                        }
                        string rawBtn = GetStringParam(p, "button", "").Trim();
                        if (rawBtn.Length > 0)
                        {
                            buttonUsed = NormalizeMouseButtonName(rawBtn);
                            if (buttonUsed == "double") buttonUsed = "left";
                            ReleaseAndUntrackMouseButton(buttonUsed);
                            affectedCount = 1;
                        }
                        else
                        {
                            List<string> btnsCopy;
                            lock (_heldInputLock)
                            {
                                btnsCopy = new List<string>(_heldPhysicalButtons);
                            }
                            for (int bi = btnsCopy.Count - 1; bi >= 0; bi--)
                            {
                                ReleaseAndUntrackMouseButton(btnsCopy[bi]);
                                affectedCount++;
                            }
                        }
                        methodUsed = "Physical_SendInput_MouseUp";
                    }
                }
                finally
                {
                    _physicalScopeDepth--;
                    if (ownsScope)
                    {
                        ReleaseAllHeldPhysicalInputs();
                        RestorePhysicalSnapshot(physSnap, false);
                        if (lockScope != null)
                        {
                            try { lockScope.Dispose(); } catch { }
                        }
                    }
                }

                if (aborted)
                {
                    sw.Stop();
                    return BuildAbortedResponse(action, hwnd, before, sw.ElapsedMilliseconds);
                }
                if (guardFailed)
                {
                    sw.Stop();
                    return BuildForegroundGuardFailureResponse(action, hwnd, inBatch, sw.ElapsedMilliseconds, before, fgActualDiag, winAtPointDiag);
                }

                sw.Stop();
                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["action"] = action;
                res["physical_input_used"] = true;
                if (hwnd != IntPtr.Zero) res["hwnd"] = FormatHwnd(hwnd);
                if (hasPoint)
                {
                    res["screen_x"] = screenX;
                    res["screen_y"] = screenY;
                }
                if (autoDetectedScreenCoords)
                {
                    res["auto_detected_screen_coords"] = true;
                }
                if (!string.IsNullOrEmpty(buttonUsed)) res["button"] = buttonUsed;
                if (affectedCount > 0) res["count"] = affectedCount;
                if (!string.IsNullOrEmpty(dismissedPopupHwnd))
                {
                    res["dismissed_transient_popup"] = dismissedPopupHwnd;
                }
                res["reason"] = reason;
                if (inBatch)
                {
                    res["method_used"] = methodUsed;
                    res["duration_ms"] = sw.ElapsedMilliseconds;
                    res["focus_stolen"] = true;
                }
                else
                {
                    AttachAntiHallucinationTelemetry(res, methodUsed, sw.ElapsedMilliseconds, hwnd, before);
                }
                return res;
            }
            finally
            {
                if (!inBatch)
                {
                    EndActiveOperation();
                }
            }
        }

        private bool ExecutePhysicalMouseClick(int x, int y, string button, int holdMs = 0)
        {
            int clampedX;
            int clampedY;
            int nx;
            int ny;
            NormalizeVirtualDesktopPoint(x, y, out clampedX, out clampedY, out nx, out ny);
            SendPhysicalMouseMove(clampedX, clampedY);
            string normBtn = NormalizeMouseButtonName(button);
            if (holdMs > 0 && normBtn != "double")
            {
                PressAndTrackMouseButton(normBtn);
                try
                {
                    return SleepWithPanicCheck(holdMs);
                }
                finally
                {
                    ReleaseAndUntrackMouseButton(normBtn);
                }
            }

            uint downFlag = MouseButtonToFlag(normBtn, true);
            uint upFlag = MouseButtonToFlag(normBtn, false);
            uint absVirtualMove = NativeMethods.MOUSEEVENTF_MOVE | NativeMethods.MOUSEEVENTF_ABSOLUTE | NativeMethods.MOUSEEVENTF_VIRTUALDESK;

            int clicks = normBtn == "double" ? 2 : 1;
            for (int i = 0; i < clicks; i++)
            {
                NativeMethods.INPUT[] inputs = new NativeMethods.INPUT[2];
                inputs[0].type = NativeMethods.INPUT_MOUSE;
                inputs[0].U.mi.dx = nx;
                inputs[0].U.mi.dy = ny;
                inputs[0].U.mi.dwFlags = downFlag | absVirtualMove;
                inputs[0].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                inputs[1].type = NativeMethods.INPUT_MOUSE;
                inputs[1].U.mi.dx = nx;
                inputs[1].U.mi.dy = ny;
                inputs[1].U.mi.dwFlags = upFlag | absVirtualMove;
                inputs[1].U.mi.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                NativeMethods.SendInput(2, inputs, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
                if (clicks == 2 && i == 0) Thread.Sleep(40);
            }
            return true;
        }

        private static void ExecutePhysicalUnicodeTyping(string text, bool pressEnter)
        {
            if (!string.IsNullOrEmpty(text))
            {
                List<NativeMethods.INPUT> list = new List<NativeMethods.INPUT>(text.Length * 2);
                for (int i = 0; i < text.Length; i++)
                {
                    ushort ch = (ushort)text[i];
                    NativeMethods.INPUT down = new NativeMethods.INPUT();
                    down.type = NativeMethods.INPUT_KEYBOARD;
                    down.U.ki.wScan = ch;
                    down.U.ki.dwFlags = NativeMethods.KEYEVENTF_UNICODE;
                    down.U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                    list.Add(down);

                    NativeMethods.INPUT up = new NativeMethods.INPUT();
                    up.type = NativeMethods.INPUT_KEYBOARD;
                    up.U.ki.wScan = ch;
                    up.U.ki.dwFlags = NativeMethods.KEYEVENTF_UNICODE | NativeMethods.KEYEVENTF_KEYUP;
                    up.U.ki.dwExtraInfo = InputLockGuard.AiMagicTagIntPtr;
                    list.Add(up);
                }
                NativeMethods.INPUT[] arr = list.ToArray();
                NativeMethods.SendInput((uint)arr.Length, arr, Marshal.SizeOf(typeof(NativeMethods.INPUT)));
            }

            if (pressEnter)
            {
                SendPhysicalVirtualKey(NativeMethods.VK_RETURN, false);
            }
        }


    }
}
