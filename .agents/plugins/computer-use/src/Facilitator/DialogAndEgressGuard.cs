// ============================================================================
// Module 16/16: Facilitator/DialogAndEgressGuard.cs
// Modal Dialog Auto-Detection, Auto-Unminimize, Egress State-Delta,
// Anti-Silent-No-Op Detector & Output Hygiene (available_windows) (v2.5.0 - Pilastri 4, 5, 7)
// ============================================================================
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

namespace Antigravity.ComputerUse
{
    internal sealed class ActionPreState
    {
        public IntPtr TargetHwnd;
        public string BeforeTitle;
        public bool WasIconic;
        public bool HasBeforeValue;
        public string BeforeValue;

        // v2.6.0 Rich Pre-State for CoachAndVerificationGuard (< 4ms)
        public uint TargetPid;
        public int SamePidVisibleWindowCount;
        public ulong SamePidVisibleWindowHash;
        public int ElementControlType;
        public bool ElementIsEnabled;
        public string ElementName;
        public int BeforeToggleState;
        public int BeforeSelectionState;
        public bool SupportsToggle;
        public bool SupportsSelection;
        public bool SupportsInvoke;
        public IntPtr EditChildHwnd;
        public int BeforeEditTextLength;
        public bool HasElementSnapshot;
    }

    internal sealed partial class WorkerEngine
    {
        private static readonly HashSet<string> OutputHygieneExcludedProcesses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "ComputerUseWorker",
            "ComputerUseWorker.exe",
            "StopOverlay",
            "StopOverlay.exe",
            "PiPHost",
            "PiPHost.exe"
        };

        private static readonly HashSet<string> OutputHygieneExcludedClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "Progman",
            "WorkerW",
            "NotifyIconOverflowWindow",
            "TopLevelWindowForOverflowXamlIsland",
            "IME",
            "MSCTFIME UI",
            "SysShadow",
            "tooltips_class32"
        };

        private static readonly HashSet<string> ReadOnlyEgressActions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "sleep",
            "sleep_ms",
            "wait",
            "wait_ms",
            "read",
            "read_value",
            "get_value",
            "expect",
            "wait_el",
            "wait_for_window",
            "wait_window_closed",
            "find",
            "observe",
            "cu_observe",
            "screenshot",
            "bg_screenshot",
            "cu_screenshot",
            "grid_get",
            "watch",
            "wait_change",
            "wait_for",
            "cu_watch"
        };

        // ====================================================================
        // Pilastro 4A: Centralized Auto-Unminimize
        // ====================================================================
        internal bool EnsureWindowRestoredIfMinimized(IntPtr hwnd, string actionName, Dictionary<string, object> p)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd))
            {
                return false;
            }
            string act = (actionName ?? "").Trim().ToLowerInvariant();
            if (act == "close" || act == "close_window" || act == "close_app" || act == "quit" || act == "exit" ||
                act == "launch_app" || act == "launch" || act == "start_app" || act == "minimize")
            {
                return false;
            }
            if (act == "window_state")
            {
                string st = GetStringParam(p, "state", "").Trim().ToLowerInvariant();
                if (st == "minimize" || st == "minimized")
                {
                    return false;
                }
            }
            if (!NativeMethods.IsIconic(hwnd))
            {
                return false;
            }
            if (!GetBoolParam(p, "auto_restore_minimized", true))
            {
                return false;
            }

            bool restored = EnsureWindowUnminimized(hwnd, p);
            if (NativeMethods.IsIconic(hwnd))
            {
                NativeMethods.ShowWindow(hwnd, NativeMethods.SW_RESTORE);
                Thread.Sleep(80);
                restored = !NativeMethods.IsIconic(hwnd) || restored;
            }
            return restored;
        }

        // ====================================================================
        // Pilastro 4B: Modal Dialog Auto-Detection (Win32 + WinUI ContentDialog)
        // ====================================================================
        private static readonly string[] WinUiModalPopupExtraTokens = new string[]
        {
            "sostituisci",
            "replace",
            "continue",
            "delete",
            "chiudi",
            "close",
            "applica",
            "apply",
            "si"
        };

        private static bool IsWinUiWindowedPopupClass(string cls)
        {
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "Microsoft.UI.Content.PopupWindowSiteBridge", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "Xaml_WindowedPopupClass", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsTransientNonModalMenuClass(string cls)
        {
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "#32768", StringComparison.Ordinal) ||
                   string.Equals(cls, "DropDown", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "ComboLBox", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsModalPopupClass(string cls)
        {
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "#32770", StringComparison.Ordinal) ||
                   IsWinUiWindowedPopupClass(cls);
        }

        private static bool MatchesAnyModalDecisionButtonName(string normName)
        {
            if (string.IsNullOrEmpty(normName)) return false;
            return MatchesModalButtonName(normName, FacilitatorModalButtonTokens) ||
                   MatchesModalButtonName(normName, WinUiModalPopupExtraTokens);
        }

        internal bool PopupHasModalDecisionButton(IntPtr popupHwnd, int budgetMs)
        {
            if (popupHwnd == IntPtr.Zero || _uia2 == IntPtr.Zero || !NativeMethods.IsWindow(popupHwnd))
            {
                return false;
            }

            Stopwatch sw = Stopwatch.StartNew();
            IntPtr rootEl = UiaCom.ElementFromHandle(_uia2, popupHwnd);
            if (rootEl == IntPtr.Zero) return false;

            IntPtr btnCond = IntPtr.Zero;
            IntPtr arr = IntPtr.Zero;
            try
            {
                btnCond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_ControlTypePropertyId, 50000);
                if (btnCond == IntPtr.Zero) return false;

                arr = UiaCom.ElementFindAll(rootEl, UiaCom.TreeScope_Subtree, btnCond);
                int len = UiaCom.GetArrayLength(arr);
                int maxScan = Math.Min(len, 24);
                for (int i = 0; i < maxScan && sw.ElapsedMilliseconds < budgetMs; i++)
                {
                    IntPtr bEl = UiaCom.GetArrayElement(arr, i);
                    if (bEl == IntPtr.Zero) continue;
                    try
                    {
                        if (!UiaCom.GetElementIsEnabled(bEl) || UiaCom.GetElementIsOffscreen(bEl))
                        {
                            continue;
                        }
                        string bName = (UiaCom.GetElementName(bEl) ?? "").Trim();
                        if (bName.Length == 0) continue;
                        string normName = NormalizeSearchText(bName);
                        if (MatchesAnyModalDecisionButtonName(normName))
                        {
                            return true;
                        }
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref bEl);
                    }
                }
            }
            catch
            {
            }
            finally
            {
                UiaCom.SafeRelease(ref arr);
                UiaCom.SafeRelease(ref btnCond);
                UiaCom.SafeRelease(ref rootEl);
            }
            return false;
        }

        internal bool IsWindowRealBlockingModalPopup(IntPtr candidateHwnd, IntPtr ownerHwnd, string cls)
        {
            if (candidateHwnd == IntPtr.Zero || !NativeMethods.IsWindow(candidateHwnd))
            {
                return false;
            }
            string effectiveCls = !string.IsNullOrEmpty(cls) ? cls : (NativeMethods.GetWindowClass(candidateHwnd) ?? "");
            if (OutputHygieneExcludedClasses.Contains(effectiveCls) || IsTransientNonModalMenuClass(effectiveCls))
            {
                return false;
            }
            // Standard Win32 modal dialogs (#32770: Save As, Confirm Save As, MessageBox, etc.) are always blocking modals.
            if (string.Equals(effectiveCls, "#32770", StringComparison.Ordinal))
            {
                return true;
            }
            // WinUI windowed popups (Host popup: PopupWindowSiteBridge / Xaml_WindowedPopupClass)
            // are blocking modals ONLY if the owner window is disabled OR the popup hosts a modal decision Button.
            if (IsWinUiWindowedPopupClass(effectiveCls))
            {
                if (ownerHwnd != IntPtr.Zero && NativeMethods.IsWindow(ownerHwnd) && !NativeMethods.IsWindowEnabled(ownerHwnd))
                {
                    return true;
                }
                return PopupHasModalDecisionButton(candidateHwnd, 6);
            }
            return true;
        }

        private IntPtr FindInWindowContentDialogElement(IntPtr ownerHwnd, int budgetMs, out List<IntPtr> dialogButtons)
        {
            dialogButtons = new List<IntPtr>();
            if (ownerHwnd == IntPtr.Zero || !NativeMethods.IsWindow(ownerHwnd) || !NativeMethods.IsWindowVisible(ownerHwnd))
            {
                return IntPtr.Zero;
            }
            if (_uia2 == IntPtr.Zero) return IntPtr.Zero;

            Stopwatch sw = Stopwatch.StartNew();
            IntPtr rootEl = UiaCom.ElementFromHandle(_uia2, ownerHwnd);
            if (rootEl == IntPtr.Zero) return IntPtr.Zero;

            IntPtr walker = UiaCom.GetControlViewWalker(_uia2);
            if (walker == IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref rootEl);
                return IntPtr.Zero;
            }

            IntPtr foundDialogEl = IntPtr.Zero;
            try
            {
                // Shallow BFS (depth <= 3, max 45 nodes, strict budgetMs <= 8ms) looking for WinUI ContentDialog / Dialog Window
                Queue<KeyValuePair<IntPtr, int>> queue = new Queue<KeyValuePair<IntPtr, int>>();
                IntPtr child = UiaCom.WalkerGetFirstChild(walker, rootEl);
                int visited = 0;
                while (child != IntPtr.Zero && visited < 45 && sw.ElapsedMilliseconds < budgetMs)
                {
                    queue.Enqueue(new KeyValuePair<IntPtr, int>(child, 1));
                    child = UiaCom.WalkerGetNextSibling(walker, child);
                    visited++;
                }

                while (queue.Count > 0)
                {
                    KeyValuePair<IntPtr, int> cur = queue.Dequeue();
                    IntPtr el = cur.Key;
                    int depth = cur.Value;
                    bool keepEl = false;

                    try
                    {
                        if (foundDialogEl == IntPtr.Zero && sw.ElapsedMilliseconds < budgetMs)
                        {
                            int ct = UiaCom.GetElementControlType(el);
                            // Window (50032), Pane (50033), Custom (50025), Group (50026)
                            if (ct == 50032 || ct == 50033 || ct == 50025 || ct == 50026)
                            {
                                string cls = UiaCom.GetElementClassName(el) ?? "";
                                string aid = UiaCom.GetElementAutomationId(el) ?? "";
                                bool looksLikeDialog =
                                    ct == 50032 ||
                                    cls.IndexOf("ContentDialog", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    cls.IndexOf("Dialog", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    aid.IndexOf("ContentDialog", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    aid.IndexOf("Dialog", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    string.Equals(cls, "Popup", StringComparison.OrdinalIgnoreCase);

                                if (looksLikeDialog && !UiaCom.GetElementIsOffscreen(el))
                                {
                                    List<IntPtr> btns = CollectShallowDialogButtons(walker, el, 3, 6, sw, budgetMs + 4);
                                    if (btns.Count > 0 && HasStrongModalButtonElement(btns))
                                    {
                                        foundDialogEl = el;
                                        dialogButtons = btns;
                                        keepEl = true;
                                    }
                                    else
                                    {
                                        ReleaseElementList(btns);
                                    }
                                }
                            }

                            if (!keepEl && depth < 3 && visited < 45 && sw.ElapsedMilliseconds < budgetMs)
                            {
                                IntPtr sub = UiaCom.WalkerGetFirstChild(walker, el);
                                while (sub != IntPtr.Zero && visited < 45 && sw.ElapsedMilliseconds < budgetMs)
                                {
                                    queue.Enqueue(new KeyValuePair<IntPtr, int>(sub, depth + 1));
                                    sub = UiaCom.WalkerGetNextSibling(walker, sub);
                                    visited++;
                                }
                                if (sub != IntPtr.Zero)
                                {
                                    UiaCom.SafeRelease(ref sub);
                                }
                            }
                        }
                    }
                    finally
                    {
                        if (!keepEl)
                        {
                            UiaCom.SafeRelease(ref el);
                        }
                    }
                }
            }
            finally
            {
                UiaCom.SafeRelease(ref walker);
                UiaCom.SafeRelease(ref rootEl);
            }

            return foundDialogEl;
        }

        private static List<IntPtr> CollectShallowDialogButtons(
            IntPtr walker,
            IntPtr rootEl,
            int maxDepth,
            int maxButtons,
            Stopwatch sw,
            int maxBudgetMs)
        {
            List<IntPtr> buttons = new List<IntPtr>();
            Queue<KeyValuePair<IntPtr, int>> q = new Queue<KeyValuePair<IntPtr, int>>();
            IntPtr first = UiaCom.WalkerGetFirstChild(walker, rootEl);
            int visited = 0;
            while (first != IntPtr.Zero && visited < 40)
            {
                q.Enqueue(new KeyValuePair<IntPtr, int>(first, 1));
                first = UiaCom.WalkerGetNextSibling(walker, first);
                visited++;
            }
            if (first != IntPtr.Zero) UiaCom.SafeRelease(ref first);

            while (q.Count > 0)
            {
                KeyValuePair<IntPtr, int> item = q.Dequeue();
                IntPtr el = item.Key;
                int d = item.Value;
                bool keep = false;
                try
                {
                    if (buttons.Count < maxButtons && sw.ElapsedMilliseconds < maxBudgetMs)
                    {
                        int ct = UiaCom.GetElementControlType(el);
                        if (ct == 50000 && UiaCom.GetElementIsEnabled(el) && !UiaCom.GetElementIsOffscreen(el))
                        {
                            string bName = (UiaCom.GetElementName(el) ?? "").Trim();
                            if (bName.Length > 0)
                            {
                                buttons.Add(el);
                                keep = true;
                            }
                        }
                        else if (d < maxDepth && visited < 40)
                        {
                            IntPtr ch = UiaCom.WalkerGetFirstChild(walker, el);
                            while (ch != IntPtr.Zero && visited < 40)
                            {
                                q.Enqueue(new KeyValuePair<IntPtr, int>(ch, d + 1));
                                ch = UiaCom.WalkerGetNextSibling(walker, ch);
                                visited++;
                            }
                            if (ch != IntPtr.Zero) UiaCom.SafeRelease(ref ch);
                        }
                    }
                }
                finally
                {
                    if (!keep)
                    {
                        UiaCom.SafeRelease(ref el);
                    }
                }
            }
            return buttons;
        }

        private static bool HasStrongModalButtonElement(List<IntPtr> buttons)
        {
            if (buttons == null || buttons.Count == 0) return false;
            for (int i = 0; i < buttons.Count; i++)
            {
                string name = NormalizeSearchText(UiaCom.GetElementName(buttons[i]) ?? "");
                if (name.Length == 0) continue;
                if (MatchesModalButtonName(name, FacilitatorStrongModalTokens))
                {
                    return true;
                }
            }
            return false;
        }

        private static void ReleaseElementList(List<IntPtr> list)
        {
            if (list == null) return;
            for (int i = 0; i < list.Count; i++)
            {
                IntPtr ptr = list[i];
                UiaCom.SafeRelease(ref ptr);
            }
            list.Clear();
        }

        internal bool DetectBlockingModalDialog(
            IntPtr ownerHwnd,
            bool allowInWindowUiaCheck,
            out IntPtr dialogHwnd,
            out IntPtr inWindowDialogEl,
            out List<IntPtr> preCollectedButtons)
        {
            dialogHwnd = IntPtr.Zero;
            inWindowDialogEl = IntPtr.Zero;
            preCollectedButtons = null;

            if (ownerHwnd == IntPtr.Zero || !NativeMethods.IsWindow(ownerHwnd))
            {
                return false;
            }
            string ownerCls = NativeMethods.GetWindowClass(ownerHwnd) ?? "";
            if (IsWinUiWindowedPopupClass(ownerCls) && !NativeMethods.IsWindowVisible(ownerHwnd))
            {
                return false;
            }

            // Step 1: Fast Win32 GetLastActivePopup check (< 0.1ms)
            IntPtr lastPopup = NativeMethods.GetLastActivePopup(ownerHwnd);
            if (lastPopup != IntPtr.Zero &&
                lastPopup != ownerHwnd &&
                NativeMethods.IsWindow(lastPopup) &&
                NativeMethods.IsWindowVisible(lastPopup) &&
                !NativeMethods.IsWindowCloaked(lastPopup))
            {
                NativeMethods.RECT popRc;
                if (NativeMethods.GetWindowRect(lastPopup, out popRc) &&
                    (popRc.Right - popRc.Left) > 2 &&
                    (popRc.Bottom - popRc.Top) > 2)
                {
                    string popCls = NativeMethods.GetWindowClass(lastPopup) ?? "";
                    if (!OutputHygieneExcludedClasses.Contains(popCls) &&
                        IsWindowRealBlockingModalPopup(lastPopup, ownerHwnd, popCls))
                    {
                        dialogHwnd = lastPopup;
                        return true;
                    }
                }
            }

            // Step 2: Same-PID visible top-level modal / popup / owned dialog check
            uint ownerPid = 0;
            NativeMethods.GetWindowThreadProcessId(ownerHwnd, out ownerPid);
            if (ownerPid != 0)
            {
                bool ownerDisabled = !NativeMethods.IsWindowEnabled(ownerHwnd);
                IntPtr ownedMatch = IntPtr.Zero;
                IntPtr modalClassMatch = IntPtr.Zero;
                IntPtr enabledSamePidMatch = IntPtr.Zero;
                List<IntPtr> winUiPopupCandidates = new List<IntPtr>();

                EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
                {
                    if (hWnd == ownerHwnd) return true;
                    if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd)) return true;

                    uint winPid = 0;
                    NativeMethods.GetWindowThreadProcessId(hWnd, out winPid);
                    if (winPid != ownerPid) return true;

                    string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                    if (OutputHygieneExcludedClasses.Contains(cls) || IsTransientNonModalMenuClass(cls)) return true;

                    NativeMethods.RECT rc;
                    if (!NativeMethods.GetWindowRect(hWnd, out rc) ||
                        (rc.Right - rc.Left) <= 2 ||
                        (rc.Bottom - rc.Top) <= 2)
                    {
                        return true;
                    }

                    IntPtr gwOwner = NativeMethods.GetWindow(hWnd, NativeMethods.GW_OWNER);
                    if (gwOwner == ownerHwnd)
                    {
                        if (IsWinUiWindowedPopupClass(cls) && !ownerDisabled)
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

                    if (modalClassMatch == IntPtr.Zero &&
                        string.Equals(cls, "#32770", StringComparison.Ordinal) &&
                        (ownerDisabled || NativeMethods.IsWindowEnabled(hWnd)))
                    {
                        modalClassMatch = hWnd;
                    }
                    else if (IsWinUiWindowedPopupClass(cls) &&
                             (ownerDisabled || NativeMethods.IsWindowEnabled(hWnd)))
                    {
                        if (ownerDisabled)
                        {
                            if (modalClassMatch == IntPtr.Zero)
                            {
                                modalClassMatch = hWnd;
                            }
                        }
                        else if (winUiPopupCandidates.Count < 4)
                        {
                            winUiPopupCandidates.Add(hWnd);
                        }
                    }

                    if (ownerDisabled && enabledSamePidMatch == IntPtr.Zero && NativeMethods.IsWindowEnabled(hWnd))
                    {
                        enabledSamePidMatch = hWnd;
                    }

                    return true;
                });

                IntPtr win32Dialog = ownedMatch != IntPtr.Zero
                    ? ownedMatch
                    : modalClassMatch;
                if (win32Dialog == IntPtr.Zero && winUiPopupCandidates.Count > 0)
                {
                    for (int ci = 0; ci < winUiPopupCandidates.Count; ci++)
                    {
                        if (PopupHasModalDecisionButton(winUiPopupCandidates[ci], 6))
                        {
                            win32Dialog = winUiPopupCandidates[ci];
                            break;
                        }
                    }
                }
                if (win32Dialog == IntPtr.Zero)
                {
                    win32Dialog = enabledSamePidMatch;
                }
                if (win32Dialog != IntPtr.Zero)
                {
                    dialogHwnd = win32Dialog;
                    return true;
                }
            }

            // Step 3: Lightweight WinUI / XAML in-window ContentDialog check (< 8ms)
            if (allowInWindowUiaCheck)
            {
                List<IntPtr> btns;
                IntPtr contentDlg = FindInWindowContentDialogElement(ownerHwnd, 8, out btns);
                if (contentDlg != IntPtr.Zero)
                {
                    dialogHwnd = ownerHwnd;
                    inWindowDialogEl = contentDlg;
                    preCollectedButtons = btns;
                    return true;
                }
            }

            return false;
        }

        internal Dictionary<string, object> BuildBlockingDialogPayload(
            IntPtr dialogHwnd,
            IntPtr inWindowDialogEl,
            List<IntPtr> preCollectedButtons)
        {
            if (dialogHwnd == IntPtr.Zero || !NativeMethods.IsWindow(dialogHwnd))
            {
                return null;
            }

            string title = "";
            string cls = NativeMethods.GetWindowClass(dialogHwnd) ?? "";
            if (inWindowDialogEl != IntPtr.Zero)
            {
                title = (UiaCom.GetElementName(inWindowDialogEl) ?? "").Trim();
                string elCls = (UiaCom.GetElementClassName(inWindowDialogEl) ?? "").Trim();
                if (elCls.Length > 0) cls = elCls;
            }
            if (title.Length == 0)
            {
                title = (NativeMethods.GetWindowTitle(dialogHwnd) ?? "").Trim();
            }

            List<Dictionary<string, object>> buttonsOut = new List<Dictionary<string, object>>();
            SnapshotSession session = GetOrCreateActiveSession(dialogHwnd);
            int nextIdx = session.Entries.Count + 1;

            if (preCollectedButtons != null && preCollectedButtons.Count > 0)
            {
                for (int i = 0; i < preCollectedButtons.Count && buttonsOut.Count < 6; i++)
                {
                    IntPtr bEl = preCollectedButtons[i];
                    if (bEl == IntPtr.Zero) continue;
                    string bName = (UiaCom.GetElementName(bEl) ?? "").Trim();
                    if (bName.Length == 0) continue;
                    string bAid = UiaCom.GetElementAutomationId(bEl) ?? "";
                    string bCls = UiaCom.GetElementClassName(bEl) ?? "";
                    IntPtr bNative = UiaCom.GetElementNativeHwnd(bEl);
                    string refId = FindOrRegisterElementInSession(session, bEl, dialogHwnd, bNative, "Button", bName, bAid, bCls, ref nextIdx);
                    Dictionary<string, object> btnObj = new Dictionary<string, object>();
                    btnObj["name"] = bName;
                    btnObj["ref_id"] = refId;
                    buttonsOut.Add(btnObj);
                }
            }
            else if (_uia2 != IntPtr.Zero)
            {
                IntPtr rootEl = inWindowDialogEl != IntPtr.Zero
                    ? inWindowDialogEl
                    : UiaCom.ElementFromHandle(_uia2, dialogHwnd);
                bool releaseRoot = (inWindowDialogEl == IntPtr.Zero && rootEl != IntPtr.Zero);
                if (rootEl != IntPtr.Zero)
                {
                    IntPtr btnCond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_ControlTypePropertyId, 50000);
                    IntPtr arr = IntPtr.Zero;
                    try
                    {
                        if (btnCond != IntPtr.Zero)
                        {
                            arr = UiaCom.ElementFindAll(rootEl, UiaCom.TreeScope_Subtree, btnCond);
                            int len = UiaCom.GetArrayLength(arr);
                            int maxScanBtns = Math.Min(len, 48);
                            List<Dictionary<string, object>> priorityBtns = new List<Dictionary<string, object>>();
                            List<Dictionary<string, object>> fallbackBtns = new List<Dictionary<string, object>>();
                            for (int i = 0; i < maxScanBtns; i++)
                            {
                                IntPtr bEl = UiaCom.GetArrayElement(arr, i);
                                if (bEl == IntPtr.Zero) continue;
                                try
                                {
                                    if (!UiaCom.GetElementIsEnabled(bEl) || UiaCom.GetElementIsOffscreen(bEl)) continue;
                                    string bName = (UiaCom.GetElementName(bEl) ?? "").Trim();
                                    if (bName.Length == 0) continue;
                                    bool isPriority = MatchesAnyModalDecisionButtonName(NormalizeSearchText(bName));
                                    if (!isPriority && fallbackBtns.Count >= 6) continue;
                                    if (isPriority && priorityBtns.Count >= 6) continue;
                                    string bAid = UiaCom.GetElementAutomationId(bEl) ?? "";
                                    string bCls = UiaCom.GetElementClassName(bEl) ?? "";
                                    IntPtr bNative = UiaCom.GetElementNativeHwnd(bEl);
                                    string refId = FindOrRegisterElementInSession(session, bEl, dialogHwnd, bNative, "Button", bName, bAid, bCls, ref nextIdx);
                                    Dictionary<string, object> btnObj = new Dictionary<string, object>();
                                    btnObj["name"] = bName;
                                    btnObj["ref_id"] = refId;
                                    if (isPriority)
                                    {
                                        priorityBtns.Add(btnObj);
                                    }
                                    else
                                    {
                                        fallbackBtns.Add(btnObj);
                                    }
                                }
                                finally
                                {
                                    UiaCom.SafeRelease(ref bEl);
                                }
                            }
                            for (int pi = 0; pi < priorityBtns.Count && buttonsOut.Count < 6; pi++)
                            {
                                buttonsOut.Add(priorityBtns[pi]);
                            }
                            for (int fi = 0; fi < fallbackBtns.Count && buttonsOut.Count < 6; fi++)
                            {
                                buttonsOut.Add(fallbackBtns[fi]);
                            }
                        }
                    }
                    finally
                    {
                        UiaCom.SafeRelease(ref arr);
                        UiaCom.SafeRelease(ref btnCond);
                        if (releaseRoot) UiaCom.SafeRelease(ref rootEl);
                    }
                }
            }

            Dictionary<string, object> primaryEdit = TryExtractDialogPrimaryEdit(dialogHwnd, inWindowDialogEl, session, ref nextIdx);

            Dictionary<string, object> payload = new Dictionary<string, object>();
            payload["hwnd"] = FormatHwnd(dialogHwnd);
            if (title.Length > 0) payload["title"] = title;
            if (cls.Length > 0) payload["class_name"] = cls;
            if (buttonsOut.Count > 0) payload["buttons"] = buttonsOut;
            if (primaryEdit != null) payload["primary_edit"] = primaryEdit;
            return payload;
        }

        internal bool TryAutoRetargetActionToBlockingDialog(
            IntPtr ownerHwnd,
            string action,
            Dictionary<string, object> p,
            out IntPtr retargetedHwnd,
            out IntPtr matchedEl,
            out Dictionary<string, object> blockingDialogPayload)
        {
            retargetedHwnd = IntPtr.Zero;
            matchedEl = IntPtr.Zero;
            blockingDialogPayload = null;

            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (actLow != "invoke" && actLow != "click" && actLow != "set_value" &&
                actLow != "win32_click" && actLow != "msaa_default_action" && actLow != "double_click")
            {
                return false;
            }

            IntPtr dialogHwnd;
            IntPtr inWindowDialogEl;
            List<IntPtr> preButtons;
            if (!DetectBlockingModalDialog(ownerHwnd, true, out dialogHwnd, out inWindowDialogEl, out preButtons))
            {
                return false;
            }

            try
            {
                // First, try to match the selector inside the detected modal dialog (supporting bilingual IT <-> EN)
                if (dialogHwnd != IntPtr.Zero && dialogHwnd != ownerHwnd)
                {
                    IntPtr found = FindSingleElementBySelectors(dialogHwnd, p);
                    if (found != IntPtr.Zero)
                    {
                        retargetedHwnd = dialogHwnd;
                        matchedEl = found;
                        return true;
                    }
                }
                else if (inWindowDialogEl != IntPtr.Zero && preButtons != null && preButtons.Count > 0)
                {
                    string wantQuery = GetStringParam(p, "target_name_contains",
                        GetStringParam(p, "name",
                            GetStringParam(p, "contains", ""))).Trim();
                    if (wantQuery.Length > 0)
                    {
                        string normQ = NormalizeSearchText(wantQuery);
                        string strippedQ = StripNaturalTargetPrefix(normQ);
                        List<string> bilingual = ExpandBilingualSearchTerms(wantQuery);

                        IntPtr bestBtn = IntPtr.Zero;
                        int bestScore = 0;
                        int bestCount = 0;
                        for (int i = 0; i < preButtons.Count; i++)
                        {
                            string bName = (UiaCom.GetElementName(preButtons[i]) ?? "").Trim();
                            int tier;
                            int sc = ScoreElementNameCascade(bName, normQ, strippedQ, bilingual, out tier);
                            if (sc > bestScore)
                            {
                                bestScore = sc;
                                bestBtn = preButtons[i];
                                bestCount = 1;
                            }
                            else if (sc > 0 && sc == bestScore)
                            {
                                bestCount++;
                            }
                        }

                        if (bestBtn != IntPtr.Zero && bestCount == 1)
                        {
                            Marshal.AddRef(bestBtn);
                            retargetedHwnd = ownerHwnd;
                            matchedEl = bestBtn;
                            return true;
                        }
                    }
                }

                // Selector did not unambiguously match a control on the modal: expose blocking_dialog payload
                blockingDialogPayload = BuildBlockingDialogPayload(dialogHwnd, inWindowDialogEl, preButtons);
                return false;
            }
            finally
            {
                ReleaseElementList(preButtons);
                UiaCom.SafeRelease(ref inWindowDialogEl);
            }
        }

        // ====================================================================
        // Pilastro 5: Egress State-Delta & Anti-Silent-No-Op Detector (< 5ms)
        // ====================================================================
        internal bool TryReadElementValueFast(IntPtr el, out string value)
        {
            value = null;
            if (el == IntPtr.Zero) return false;
            try
            {
                string uiaVal = UiaCom.ValueGetCurrentValue(el);
                if (uiaVal != null)
                {
                    value = uiaVal;
                    return true;
                }
                IntPtr nativeHwnd = UiaCom.GetElementNativeHwnd(el);
                if (nativeHwnd != IntPtr.Zero && NativeMethods.IsWindow(nativeHwnd))
                {
                    IntPtr lenPtr = IntPtr.Zero;
                    IntPtr okLen = NativeMethods.SendMessageTimeout(
                        nativeHwnd,
                        NativeMethods.WM_GETTEXTLENGTH,
                        IntPtr.Zero,
                        IntPtr.Zero,
                        NativeMethods.SMTO_ABORTIFHUNG,
                        40,
                        out lenPtr);
                    if (okLen != IntPtr.Zero)
                    {
                        int len = lenPtr.ToInt32();
                        if (len == 0)
                        {
                            value = "";
                            return true;
                        }
                        if (len > 0 && len < 8192)
                        {
                            value = NativeMethods.GetControlWin32Text(nativeHwnd);
                            return true;
                        }
                    }
                }
            }
            catch
            {
            }
            return false;
        }

        internal ActionPreState CaptureActionPreState(IntPtr hwnd, IntPtr el, string action)
        {
            ActionPreState st = new ActionPreState();
            st.TargetHwnd = hwnd;
            st.BeforeTitle = "";
            st.WasIconic = false;
            st.HasBeforeValue = false;
            st.BeforeValue = null;

            if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
            {
                st.BeforeTitle = (NativeMethods.GetWindowTitle(hwnd) ?? "").Trim();
                st.WasIconic = NativeMethods.IsIconic(hwnd);
            }

            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (actLow == "set_value" && el != IntPtr.Zero)
            {
                string beforeVal;
                if (TryReadElementValueFast(el, out beforeVal))
                {
                    st.HasBeforeValue = true;
                    st.BeforeValue = beforeVal;
                }
            }
            return st;
        }

        internal void AttachEgressStateDelta(
            Dictionary<string, object> res,
            ActionPreState pre,
            IntPtr targetHwnd,
            IntPtr el,
            string action,
            string requestedValue)
        {
            if (res == null || pre == null) return;
            bool ok = res.ContainsKey("ok") && res["ok"] is bool && (bool)res["ok"];
            if (!ok) return;

            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (ReadOnlyEgressActions.Contains(actLow))
            {
                return;
            }

            // 1. Title change delta (< 0.1ms)
            if (targetHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetHwnd))
            {
                string afterTitle = (NativeMethods.GetWindowTitle(targetHwnd) ?? "").Trim();
                if (!string.IsNullOrEmpty(pre.BeforeTitle) &&
                    !string.IsNullOrEmpty(afterTitle) &&
                    !string.Equals(pre.BeforeTitle, afterTitle, StringComparison.Ordinal))
                {
                    Dictionary<string, object> titleDelta = new Dictionary<string, object>();
                    titleDelta["before"] = pre.BeforeTitle;
                    titleDelta["after"] = afterTitle;
                    res["title_changed"] = titleDelta;
                }

                // 2. Blocking modal dialog check (< 3ms Win32 fast path; in-window check only on close/shortcut/save actions)
                if (!res.ContainsKey("blocking_dialog"))
                {
                    bool checkInWindow = (actLow == "close" || actLow == "close_window" || actLow == "close_app" ||
                                          actLow == "physical_type" || actLow == "send_keys" || actLow == "send_keys_post" ||
                                          actLow == "invoke");
                    IntPtr dlgHwnd;
                    IntPtr inWinDlgEl;
                    List<IntPtr> preBtns;
                    if (DetectBlockingModalDialog(targetHwnd, checkInWindow, out dlgHwnd, out inWinDlgEl, out preBtns))
                    {
                        try
                        {
                            Dictionary<string, object> dlgPayload = BuildBlockingDialogPayload(dlgHwnd, inWinDlgEl, preBtns);
                            if (dlgPayload != null)
                            {
                                res["blocking_dialog"] = dlgPayload;
                            }
                        }
                        finally
                        {
                            ReleaseElementList(preBtns);
                            UiaCom.SafeRelease(ref inWinDlgEl);
                        }
                    }
                }
            }

            // 3. Anti-Silent-No-Op Detector (ONLY for set_value with non-empty requested value; zero false positives)
            if (actLow == "set_value" &&
                !string.IsNullOrEmpty(requestedValue) &&
                el != IntPtr.Zero &&
                pre.HasBeforeValue)
            {
                string afterVal;
                if (TryReadElementValueFast(el, out afterVal) &&
                    afterVal != null &&
                    string.Equals(afterVal, pre.BeforeValue, StringComparison.Ordinal) &&
                    !string.Equals(afterVal, requestedValue, StringComparison.Ordinal))
                {
                    res["no_visible_change"] = true;
                    if (!res.ContainsKey("hint"))
                    {
                        res["hint"] = "set_value returned ok but control value did not change; verify focus/read-only state or try atomic_physical typing.";
                    }
                }
            }
        }

        // ====================================================================
        // Pilastro 7: Output Hygiene — Top Available Real User Windows
        // ====================================================================
        internal List<Dictionary<string, object>> BuildTopAvailableWindows(int maxCount)
        {
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            if (maxCount <= 0) return list;

            int selfPid = Process.GetCurrentProcess().Id;

            EnumInteractiveWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (list.Count >= maxCount) return false;
                if (hWnd == IntPtr.Zero || !NativeMethods.IsWindowVisible(hWnd)) return true;

                bool isMin = NativeMethods.IsIconic(hWnd);
                if (!isMin && NativeMethods.IsWindowCloaked(hWnd)) return true;

                string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                if (OutputHygieneExcludedClasses.Contains(cls)) return true;

                string title = (NativeMethods.GetWindowTitle(hWnd) ?? "").Trim();
                if (title.Length == 0) return true;

                NativeMethods.RECT rc;
                if (!NativeMethods.GetWindowRect(hWnd, out rc)) return true;
                if (!isMin && ((rc.Right - rc.Left) <= 10 || (rc.Bottom - rc.Top) <= 10))
                {
                    return true;
                }

                uint winPid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out winPid);
                if ((int)winPid == selfPid) return true;

                string exePath = NativeMethods.QueryProcessExePath(winPid);
                string procName = !string.IsNullOrEmpty(exePath) ? Path.GetFileName(exePath) : GetProcessNameSafe((int)winPid);
                if (string.IsNullOrEmpty(procName) ||
                    OutputHygieneExcludedProcesses.Contains(procName) ||
                    IsAntigravityProcess(procName, exePath))
                {
                    return true;
                }

                Dictionary<string, object> entry = new Dictionary<string, object>();
                entry["hwnd"] = FormatHwnd(hWnd);
                entry["process"] = procName;
                entry["title"] = title;
                list.Add(entry);
                return true;
            });

            return list;
        }
    }
}
