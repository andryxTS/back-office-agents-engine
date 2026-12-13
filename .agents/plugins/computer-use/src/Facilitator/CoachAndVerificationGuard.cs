// ============================================================================
// Module 17/17: Facilitator/CoachAndVerificationGuard.cs
// Anti-Hallucination Engine (v2.6.0):
//  - Universal Pending State Detector (pending_dialog_action, still_unsaved, window_still_open)
//  - Primary Edit extraction for Save/Open dialogs (blocking_dialog.primary_edit)
//  - Zero-False-Positive Universal No-Op Detector (no_visible_change + coaching_hint)
//  - Actionable Reality Snapshot (< 600 bytes) for expect / wait_el / wait_for_window / wait_window_closed
// Pure C# 5 / .NET Framework 4.0 x64 - Zero NuGet / Zero PIA
// ============================================================================
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace Antigravity.ComputerUse
{
    internal sealed class ActionPostElementState
    {
        public bool HasAfterValue;
        public string AfterValue;
        public int AfterToggleState;
        public int AfterSelectionState;
        public string AfterName;

        public ActionPostElementState()
        {
            HasAfterValue = false;
            AfterValue = null;
            AfterToggleState = -1;
            AfterSelectionState = -1;
            AfterName = null;
        }
    }

    internal sealed partial class WorkerEngine
    {
        private static readonly JavaScriptSerializer RealityBudgetSerializer = CreateRealityBudgetSerializer();

        private static JavaScriptSerializer CreateRealityBudgetSerializer()
        {
            JavaScriptSerializer ser = new JavaScriptSerializer();
            ser.MaxJsonLength = 65536;
            ser.RecursionLimit = 32;
            return ser;
        }

        private static readonly HashSet<int> StaticNonInteractiveControlTypes = new HashSet<int>
        {
            50020, // Text
            50006, // Image
            50017, // StatusBar
            50038, // Separator
            50022, // ToolTip
            50037  // TitleBar
        };

        private static readonly string[] SaveDialogEditHints = new string[]
        {
            "nome file",
            "file name",
            "filename",
            "nome del file",
            "percorso",
            "path",
            "save as"
        };

        private static readonly string[] SearchEditExclusions = new string[]
        {
            "cerca",
            "search",
            "filtro",
            "filter",
            "indirizzo",
            "address"
        };

        private static readonly HashSet<string> ListViewColumnEditNames = new HashSet<string>(StringComparer.Ordinal)
        {
            "nome",
            "name",
            "ultima modifica",
            "date modified",
            "data modifica",
            "tipo",
            "type",
            "dimensione",
            "size"
        };

        private static IntPtr ElementFindFirstFast(IntPtr element, int scope, IntPtr condition)
        {
            if (element == IntPtr.Zero || condition == IntPtr.Zero) return IntPtr.Zero;
            IntPtr found = IntPtr.Zero;
            int hr = UiaCom.GetVtableDelegate<UiaCom.FindElementsDelegate>(element, 5)(element, scope, condition, out found);
            return hr == 0 ? found : IntPtr.Zero;
        }

        private static bool IsElementValueReadOnly(IntPtr el)
        {
            if (el == IntPtr.Zero) return false;
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_ValuePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                int isReadOnly = 0;
                int hr = UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 5)(pat, out isReadOnly);
                return hr == 0 && isReadOnly != 0;
            }
            catch
            {
                return false;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private static bool IsExcludedDialogEditCandidate(string eName, string eAid, string lowName, string lowAid)
        {
            if (!string.IsNullOrEmpty(eAid) && eAid.StartsWith("System.", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            if (!string.IsNullOrEmpty(lowName) && ListViewColumnEditNames.Contains(lowName))
            {
                return true;
            }
            for (int s = 0; s < SearchEditExclusions.Length; s++)
            {
                if ((!string.IsNullOrEmpty(lowName) && lowName.IndexOf(SearchEditExclusions[s], StringComparison.Ordinal) >= 0) ||
                    (!string.IsNullOrEmpty(lowAid) && lowAid.IndexOf(SearchEditExclusions[s], StringComparison.Ordinal) >= 0))
                {
                    return true;
                }
            }
            return false;
        }

        private IntPtr TryFastPathFileDialogPrimaryEdit(IntPtr rootEl, IntPtr editCond)
        {
            if (rootEl == IntPtr.Zero || _uia2 == IntPtr.Zero || editCond == IntPtr.Zero)
            {
                return IntPtr.Zero;
            }

            // Fast-Path #1a: ComboBox AutomationId == "1148" (IFileSaveDialog / IFileOpenDialog File Name host) -> child Edit
            IntPtr comboTypeCond = IntPtr.Zero;
            IntPtr aid1148Cond = IntPtr.Zero;
            IntPtr comboAndCond = IntPtr.Zero;
            IntPtr comboEl = IntPtr.Zero;
            try
            {
                comboTypeCond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_ControlTypePropertyId, 50003);
                aid1148Cond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_AutomationIdPropertyId, "1148");
                if (comboTypeCond != IntPtr.Zero && aid1148Cond != IntPtr.Zero)
                {
                    comboAndCond = UiaCom.CreateAndCondition(_uia2, comboTypeCond, aid1148Cond);
                    if (comboAndCond != IntPtr.Zero)
                    {
                        comboEl = ElementFindFirstFast(rootEl, UiaCom.TreeScope_Subtree, comboAndCond);
                        if (comboEl != IntPtr.Zero)
                        {
                            IntPtr childEdit = ElementFindFirstFast(comboEl, UiaCom.TreeScope_Subtree, editCond);
                            if (childEdit != IntPtr.Zero)
                            {
                                string cName = (UiaCom.GetElementName(childEdit) ?? "").Trim();
                                string cAid = (UiaCom.GetElementAutomationId(childEdit) ?? "").Trim();
                                if (UiaCom.GetElementIsEnabled(childEdit) &&
                                    !UiaCom.GetElementIsOffscreen(childEdit) &&
                                    !IsElementValueReadOnly(childEdit) &&
                                    !IsExcludedDialogEditCandidate(cName, cAid, NormalizeSearchText(cName), cAid.ToLowerInvariant()))
                                {
                                    return childEdit;
                                }
                                UiaCom.SafeRelease(ref childEdit);
                            }
                        }
                    }
                }
            }
            catch
            {
            }
            finally
            {
                UiaCom.SafeRelease(ref comboEl);
                UiaCom.SafeRelease(ref comboAndCond);
                UiaCom.SafeRelease(ref aid1148Cond);
                UiaCom.SafeRelease(ref comboTypeCond);
            }

            // Fast-Path #1b: Direct Edit with AutomationId == "1001" (classic / Vista Save As / Open File Name edit)
            IntPtr aid1001Cond = IntPtr.Zero;
            IntPtr edit1001Cond = IntPtr.Zero;
            try
            {
                aid1001Cond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_AutomationIdPropertyId, "1001");
                if (aid1001Cond != IntPtr.Zero)
                {
                    edit1001Cond = UiaCom.CreateAndCondition(_uia2, editCond, aid1001Cond);
                    if (edit1001Cond != IntPtr.Zero)
                    {
                        IntPtr directEdit = ElementFindFirstFast(rootEl, UiaCom.TreeScope_Subtree, edit1001Cond);
                        if (directEdit != IntPtr.Zero)
                        {
                            string dName = (UiaCom.GetElementName(directEdit) ?? "").Trim();
                            string dAid = (UiaCom.GetElementAutomationId(directEdit) ?? "").Trim();
                            if (UiaCom.GetElementIsEnabled(directEdit) &&
                                !UiaCom.GetElementIsOffscreen(directEdit) &&
                                !IsElementValueReadOnly(directEdit) &&
                                !IsExcludedDialogEditCandidate(dName, dAid, NormalizeSearchText(dName), dAid.ToLowerInvariant()))
                            {
                                return directEdit;
                            }
                            UiaCom.SafeRelease(ref directEdit);
                        }
                    }
                }
            }
            catch
            {
            }
            finally
            {
                UiaCom.SafeRelease(ref edit1001Cond);
                UiaCom.SafeRelease(ref aid1001Cond);
            }

            return IntPtr.Zero;
        }

        // ====================================================================
        // A. Dialog Primary Edit Extractor & Intent/Marker Classifiers
        // ====================================================================
        internal Dictionary<string, object> TryExtractDialogPrimaryEdit(
            IntPtr dialogHwnd,
            IntPtr inWindowDialogEl,
            SnapshotSession session,
            ref int nextIdx)
        {
            if (dialogHwnd == IntPtr.Zero || _uia2 == IntPtr.Zero || session == null)
            {
                return null;
            }
            if (!NativeMethods.IsWindow(dialogHwnd))
            {
                return null;
            }

            string dlgClass = NativeMethods.GetWindowClass(dialogHwnd) ?? "";
            bool isWin32Dialog = string.Equals(dlgClass, "#32770", StringComparison.Ordinal);

            IntPtr rootEl = inWindowDialogEl != IntPtr.Zero
                ? inWindowDialogEl
                : UiaCom.ElementFromHandle(_uia2, dialogHwnd);
            bool releaseRoot = (inWindowDialogEl == IntPtr.Zero && rootEl != IntPtr.Zero);
            if (rootEl == IntPtr.Zero)
            {
                return null;
            }

            IntPtr editCond = IntPtr.Zero;
            IntPtr arr = IntPtr.Zero;
            IntPtr bestEl = IntPtr.Zero;
            string bestName = "";
            string bestAid = "";
            string bestCls = "";
            IntPtr bestNative = IntPtr.Zero;
            int bestScore = int.MinValue;

            try
            {
                editCond = UiaCom.CreatePropertyCondition(_uia2, UiaCom.UIA_ControlTypePropertyId, UiaCom.UIA_EditControlTypeId);
                if (editCond == IntPtr.Zero)
                {
                    return null;
                }

                // Fast-Path #1: O(1) lookup for Win32/Vista IFileSaveDialog / IFileOpenDialog (ComboBox 1148 -> Edit, or Edit 1001)
                if (isWin32Dialog)
                {
                    IntPtr fastEl = TryFastPathFileDialogPrimaryEdit(rootEl, editCond);
                    if (fastEl != IntPtr.Zero)
                    {
                        bestEl = fastEl;
                        bestName = (UiaCom.GetElementName(fastEl) ?? "").Trim();
                        bestAid = (UiaCom.GetElementAutomationId(fastEl) ?? "").Trim();
                        bestCls = (UiaCom.GetElementClassName(fastEl) ?? "").Trim();
                        bestNative = UiaCom.GetElementNativeHwnd(fastEl);
                    }
                }

                // Fallback extended scan (maxScan = 128) skipping ListView shell columns ("System.*", "Nome", etc.) & read-only edits
                if (bestEl == IntPtr.Zero)
                {
                    arr = UiaCom.ElementFindAll(rootEl, UiaCom.TreeScope_Subtree, editCond);
                    int len = UiaCom.GetArrayLength(arr);
                    int maxScan = Math.Min(len, 128);

                    for (int i = 0; i < maxScan; i++)
                    {
                        IntPtr cand = UiaCom.GetArrayElement(arr, i);
                        if (cand == IntPtr.Zero) continue;
                        bool keepBest = false;
                        try
                        {
                            if (!UiaCom.GetElementIsEnabled(cand) || UiaCom.GetElementIsOffscreen(cand))
                            {
                                continue;
                            }
                            if (IsElementValueReadOnly(cand))
                            {
                                continue;
                            }

                            string eName = (UiaCom.GetElementName(cand) ?? "").Trim();
                            string eAid = (UiaCom.GetElementAutomationId(cand) ?? "").Trim();
                            string eCls = (UiaCom.GetElementClassName(cand) ?? "").Trim();
                            string lowName = NormalizeSearchText(eName);
                            string lowAid = eAid.ToLowerInvariant();

                            if (IsExcludedDialogEditCandidate(eName, eAid, lowName, lowAid))
                            {
                                continue;
                            }

                            int score = 0;
                            bool matchedFileHint = false;
                            for (int h = 0; h < SaveDialogEditHints.Length; h++)
                            {
                                if (lowName.IndexOf(SaveDialogEditHints[h], StringComparison.Ordinal) >= 0)
                                {
                                    score += 100;
                                    matchedFileHint = true;
                                    break;
                                }
                            }
                            if (string.Equals(eAid, "1001", StringComparison.Ordinal) ||
                                string.Equals(eAid, "1148", StringComparison.Ordinal) ||
                                string.Equals(eAid, "FileNameControlHost", StringComparison.OrdinalIgnoreCase))
                            {
                                score += 90;
                                matchedFileHint = true;
                            }

                            if (!isWin32Dialog && !matchedFileHint)
                            {
                                // For non-#32770 dialogs, require writable edit to avoid picking read-only labels
                                if (!UiaCom.ValueIsWritable(cand))
                                {
                                    continue;
                                }
                                score += 20;
                            }
                            else if (UiaCom.ValueIsWritable(cand))
                            {
                                score += 25;
                            }

                            if (eName.Length > 0)
                            {
                                score += 10;
                            }

                            if (score > bestScore)
                            {
                                UiaCom.SafeRelease(ref bestEl);
                                bestEl = cand;
                                bestName = eName;
                                bestAid = eAid;
                                bestCls = eCls;
                                bestNative = UiaCom.GetElementNativeHwnd(cand);
                                bestScore = score;
                                keepBest = true;
                            }
                        }
                        finally
                        {
                            if (!keepBest)
                            {
                                UiaCom.SafeRelease(ref cand);
                            }
                        }
                    }
                }

                if (bestEl == IntPtr.Zero)
                {
                    return null;
                }

                string refId = FindOrRegisterElementInSession(session, bestEl, dialogHwnd, bestNative, "Edit", bestName, bestAid, bestCls, ref nextIdx);
                string displayName = bestName.Length > 0 ? bestName : (bestAid.Length > 0 ? bestAid : "Edit");
                Dictionary<string, object> editObj = new Dictionary<string, object>();
                editObj["name"] = displayName;
                editObj["ref_id"] = refId;
                return editObj;
            }
            catch
            {
                return null;
            }
            finally
            {
                UiaCom.SafeRelease(ref bestEl);
                UiaCom.SafeRelease(ref arr);
                UiaCom.SafeRelease(ref editCond);
                if (releaseRoot)
                {
                    UiaCom.SafeRelease(ref rootEl);
                }
            }
        }

        private static bool ContainsCtrlSCombo(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return false;
            string compact = raw.Trim().ToLowerInvariant().Replace(" ", "").Replace("{", "").Replace("}", "");
            if (compact == "ctrl+s" || compact == "control+s" ||
                compact == "ctrl+shift+s" || compact == "control+shift+s" ||
                compact == "shift+ctrl+s" || compact == "shift+control+s" ||
                compact == "^s" || compact == "^+s")
            {
                return true;
            }
            return compact.IndexOf("ctrl+s", StringComparison.Ordinal) >= 0 &&
                   (compact.EndsWith("ctrl+s", StringComparison.Ordinal) ||
                    compact.IndexOf("ctrl+s+", StringComparison.Ordinal) >= 0 ||
                    compact.IndexOf("ctrl+shift+s", StringComparison.Ordinal) >= 0);
        }

        private static bool ContainsAltF4Combo(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return false;
            string compact = raw.Trim().ToLowerInvariant().Replace(" ", "").Replace("{", "").Replace("}", "");
            return compact == "alt+f4" || compact == "menu+f4" || compact == "%f4" ||
                   (compact.IndexOf("alt", StringComparison.Ordinal) >= 0 && compact.IndexOf("f4", StringComparison.Ordinal) >= 0);
        }

        private static bool HasModifierInParam(Dictionary<string, object> p, string modNameLower)
        {
            if (p == null || !p.ContainsKey("modifiers") || p["modifiers"] == null) return false;
            object raw = p["modifiers"];
            string s = raw as string;
            if (s != null)
            {
                return s.ToLowerInvariant().IndexOf(modNameLower, StringComparison.Ordinal) >= 0;
            }
            IList list = raw as IList;
            if (list != null)
            {
                for (int i = 0; i < list.Count; i++)
                {
                    if (list[i] != null && list[i].ToString().ToLowerInvariant().IndexOf(modNameLower, StringComparison.Ordinal) >= 0)
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        private static bool IsExcludedNonSaveLabel(string lowSpaced)
        {
            if (string.IsNullOrEmpty(lowSpaced)) return false;
            return lowSpaced.IndexOf("non salvare", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("non_salvare", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("don't save", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("dont save", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("do not save", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("discard", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("annulla", StringComparison.Ordinal) >= 0 ||
                   lowSpaced.IndexOf("cancel", StringComparison.Ordinal) >= 0;
        }

        internal static bool IsSaveIntentAction(string action, Dictionary<string, object> p)
        {
            if (p == null) return false;
            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (ReadOnlyEgressActions.Contains(actLow))
            {
                return false;
            }

            // 1. Hotkey / keys check (Ctrl+S / Ctrl+Shift+S)
            string[] keyParamNames = new string[] { "key", "hotkey", "shortcut" };
            for (int i = 0; i < keyParamNames.Length; i++)
            {
                string kv = GetStringParam(p, keyParamNames[i], "");
                if (ContainsCtrlSCombo(kv))
                {
                    return true;
                }
            }

            if (p.ContainsKey("keys") && p["keys"] != null)
            {
                string ks = p["keys"] as string;
                if (ks != null)
                {
                    if (ContainsCtrlSCombo(ks)) return true;
                }
                else
                {
                    IList kl = p["keys"] as IList;
                    if (kl != null)
                    {
                        for (int i = 0; i < kl.Count; i++)
                        {
                            if (kl[i] != null && ContainsCtrlSCombo(kl[i].ToString()))
                            {
                                return true;
                            }
                        }
                    }
                }
            }

            if (HasModifierInParam(p, "ctrl") || HasModifierInParam(p, "control"))
            {
                string txt = GetStringParam(p, "text", GetStringParam(p, "value", GetStringParam(p, "key", ""))).Trim().ToLowerInvariant();
                if (txt == "s")
                {
                    return true;
                }
            }

            // 2. Click / invoke on a Save / Salva target (excluding Don't Save / Non salvare / Discard)
            if (actLow == "invoke" || actLow == "click" || actLow == "physical_click" ||
                actLow == "win32_click" || actLow == "msaa_default_action" || actLow == "double_click")
            {
                string[] labelKeys = new string[] { "ref", "ref_id", "target_name_contains", "name_contains", "name", "target", "contains" };
                for (int i = 0; i < labelKeys.Length; i++)
                {
                    string raw = GetStringParam(p, labelKeys[i], "");
                    if (raw.Length == 0) continue;
                    string norm = NormalizeSearchText(raw.Replace('_', ' '));
                    if (IsExcludedNonSaveLabel(norm))
                    {
                        return false;
                    }
                    if (norm.IndexOf("salva", StringComparison.Ordinal) >= 0 ||
                        norm.IndexOf("save", StringComparison.Ordinal) >= 0)
                    {
                        return true;
                    }
                }
            }

            return false;
        }

        internal static bool IsCloseIntentAction(string action, Dictionary<string, object> p, string matchedName, string refId)
        {
            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (actLow == "close_window" || actLow == "close" || actLow == "close_app" || actLow == "quit" || actLow == "exit")
            {
                return true;
            }
            if ((actLow == "invoke" || actLow == "click" || actLow == "double_click" || actLow == "win32_click" || actLow == "msaa_default_action") &&
                IsCloseButtonLabel(matchedName, refId))
            {
                return true;
            }
            if (p != null)
            {
                string[] keyParamNames = new string[] { "key", "hotkey", "shortcut" };
                for (int i = 0; i < keyParamNames.Length; i++)
                {
                    if (ContainsAltF4Combo(GetStringParam(p, keyParamNames[i], "")))
                    {
                        return true;
                    }
                }
                if (p.ContainsKey("keys") && p["keys"] != null)
                {
                    string ks = p["keys"] as string;
                    if (ks != null && ContainsAltF4Combo(ks)) return true;
                    IList kl = p["keys"] as IList;
                    if (kl != null)
                    {
                        for (int i = 0; i < kl.Count; i++)
                        {
                            if (kl[i] != null && ContainsAltF4Combo(kl[i].ToString()))
                            {
                                return true;
                            }
                        }
                    }
                }
                if (HasModifierInParam(p, "alt"))
                {
                    string txt = GetStringParam(p, "text", GetStringParam(p, "value", GetStringParam(p, "key", ""))).Trim().ToLowerInvariant();
                    if (txt == "f4" || txt == "{f4}")
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        internal static bool TitleHasUnsavedMarker(string title)
        {
            if (string.IsNullOrEmpty(title)) return false;
            string t = title.Trim();
            if (t.Length == 0) return false;
            return t.StartsWith("*", StringComparison.Ordinal) ||
                   t.EndsWith("*", StringComparison.Ordinal) ||
                   t.IndexOf(" - Modified", StringComparison.OrdinalIgnoreCase) >= 0 ||
                   t.IndexOf(" - Modificato", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        // ====================================================================
        // B. Rich Pre/Post State Capture (< 4ms) & Zero-False-Positive No-Op Detector
        // ====================================================================
        private static void ComputeSamePidVisibleWindowSignature(uint pid, out int count, out ulong sigHash)
        {
            count = 0;
            sigHash = 0UL;
            if (pid == 0) return;

            int localCount = 0;
            ulong xorAcc = 0UL;
            ulong sumAcc = 0UL;

            NativeMethods.EnumWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.IsWindowCloaked(hWnd))
                {
                    return true;
                }
                uint wPid = 0;
                NativeMethods.GetWindowThreadProcessId(hWnd, out wPid);
                if (wPid != pid)
                {
                    return true;
                }
                string cls = NativeMethods.GetWindowClass(hWnd) ?? "";
                if (OutputHygieneExcludedClasses.Contains(cls))
                {
                    return true;
                }
                localCount++;
                ulong val = unchecked((ulong)hWnd.ToInt64());
                xorAcc ^= (val * 1099511628211UL);
                sumAcc += val;
                return true;
            }, IntPtr.Zero);

            count = localCount;
            sigHash = xorAcc ^ (sumAcc << 1);
        }

        private static int QueryWin32TextLengthFast(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return -1;
            try
            {
                IntPtr lenPtr = IntPtr.Zero;
                IntPtr okLen = NativeMethods.SendMessageTimeout(
                    hwnd,
                    NativeMethods.WM_GETTEXTLENGTH,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    NativeMethods.SMTO_ABORTIFHUNG,
                    30,
                    out lenPtr);
                if (okLen != IntPtr.Zero)
                {
                    long len64 = lenPtr.ToInt64();
                    if (len64 >= 0 && len64 <= int.MaxValue)
                    {
                        return (int)len64;
                    }
                }
            }
            catch
            {
            }
            return -1;
        }

        private static bool IsEditControlClassName(string cls)
        {
            if (string.IsNullOrEmpty(cls)) return false;
            return string.Equals(cls, "Edit", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "RichEditD2DPT", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "RICHEDIT50W", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "RICHEDIT20W", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(cls, "Scintilla", StringComparison.OrdinalIgnoreCase);
        }

        private static IntPtr FindPrimaryEditChildHwndFast(IntPtr windowHwnd, IntPtr el)
        {
            if (el != IntPtr.Zero)
            {
                IntPtr elNative = UiaCom.GetElementNativeHwnd(el);
                if (elNative != IntPtr.Zero && NativeMethods.IsWindow(elNative))
                {
                    if (IsEditControlClassName(NativeMethods.GetWindowClass(elNative)))
                    {
                        return elNative;
                    }
                }
            }
            if (windowHwnd == IntPtr.Zero || !NativeMethods.IsWindow(windowHwnd))
            {
                return IntPtr.Zero;
            }

            IntPtr found = IntPtr.Zero;
            int scanned = 0;
            NativeMethods.EnumChildWindows(windowHwnd, delegate(IntPtr childHwnd, IntPtr lParam)
            {
                scanned++;
                if (scanned > 40) return false;
                if (childHwnd == IntPtr.Zero || !NativeMethods.IsWindowVisible(childHwnd))
                {
                    return true;
                }
                string cls = NativeMethods.GetWindowClass(childHwnd) ?? "";
                if (IsEditControlClassName(cls))
                {
                    found = childHwnd;
                    return false;
                }
                return true;
            }, IntPtr.Zero);
            return found;
        }

        private static int GetSelectionStateSafe(IntPtr el, out bool supported)
        {
            supported = false;
            if (el == IntPtr.Zero) return -1;
            IntPtr pat = UiaCom.ElementGetPattern(el, UiaCom.UIA_SelectionItemPatternId);
            if (pat == IntPtr.Zero) return -1;
            try
            {
                supported = true;
                int val = 0;
                int hr = UiaCom.GetVtableDelegate<UiaCom.GetIntDelegate>(pat, 6)(pat, out val);
                return hr == 0 ? (val != 0 ? 1 : 0) : -1;
            }
            catch
            {
                return -1;
            }
            finally
            {
                UiaCom.SafeRelease(ref pat);
            }
        }

        private static bool HasUiaPatternFast(IntPtr el, int patternId)
        {
            if (el == IntPtr.Zero) return false;
            IntPtr pat = UiaCom.ElementGetPattern(el, patternId);
            if (pat != IntPtr.Zero)
            {
                UiaCom.SafeRelease(ref pat);
                return true;
            }
            return false;
        }

        internal ActionPreState CaptureRichActionPreState(IntPtr hwnd, IntPtr el, string action, Dictionary<string, object> p)
        {
            ActionPreState st = CaptureActionPreState(hwnd, el, action);
            st.ElementControlType = 0;
            st.ElementIsEnabled = true;
            st.ElementName = "";
            st.BeforeToggleState = -1;
            st.BeforeSelectionState = -1;
            st.BeforeEditTextLength = -1;
            st.EditChildHwnd = IntPtr.Zero;

            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (ReadOnlyEgressActions.Contains(actLow))
            {
                return st;
            }

            if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
            {
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                st.TargetPid = pid;
                if (pid != 0)
                {
                    int wCount;
                    ulong wHash;
                    ComputeSamePidVisibleWindowSignature(pid, out wCount, out wHash);
                    st.SamePidVisibleWindowCount = wCount;
                    st.SamePidVisibleWindowHash = wHash;
                }
            }

            if (el != IntPtr.Zero)
            {
                st.HasElementSnapshot = true;
                try
                {
                    st.ElementControlType = UiaCom.GetElementControlType(el);
                    st.ElementIsEnabled = UiaCom.GetElementIsEnabled(el);
                    st.ElementName = (UiaCom.GetElementName(el) ?? "").Trim();

                    if (actLow == "toggle" || actLow == "invoke" || actLow == "click" ||
                        st.ElementControlType == 50002 || st.ElementControlType == 50013)
                    {
                        int tState = GetToggleStateSafe(el);
                        if (tState >= 0)
                        {
                            st.SupportsToggle = true;
                            st.BeforeToggleState = tState;
                        }
                    }

                    if (actLow == "select" || actLow == "add_to_selection" || actLow == "remove_from_selection" ||
                        StaticNonInteractiveControlTypes.Contains(st.ElementControlType))
                    {
                        bool selSup;
                        int selState = GetSelectionStateSafe(el, out selSup);
                        st.SupportsSelection = selSup;
                        st.BeforeSelectionState = selState;
                    }

                    if (StaticNonInteractiveControlTypes.Contains(st.ElementControlType))
                    {
                        st.SupportsInvoke = HasUiaPatternFast(el, UiaCom.UIA_InvokePatternId);
                        if (!st.HasBeforeValue)
                        {
                            string bv;
                            if (TryReadElementValueFast(el, out bv))
                            {
                                st.HasBeforeValue = true;
                                st.BeforeValue = bv;
                            }
                        }
                    }
                }
                catch
                {
                }
            }

            if (actLow == "type_text" || actLow == "physical_type" || actLow == "set_value" || actLow == "send_keys_post")
            {
                IntPtr editHwnd = FindPrimaryEditChildHwndFast(hwnd, el);
                if (editHwnd != IntPtr.Zero)
                {
                    st.EditChildHwnd = editHwnd;
                    int editLen = QueryWin32TextLengthFast(editHwnd);
                    st.BeforeEditTextLength = editLen;
                    if (!st.HasBeforeValue && editLen >= 0 && editLen <= 2048)
                    {
                        st.BeforeValue = editLen == 0 ? "" : NativeMethods.GetControlWin32Text(editHwnd);
                        st.HasBeforeValue = true;
                    }
                }
            }

            return st;
        }

        internal ActionPostElementState CapturePostElementState(IntPtr el, ActionPreState pre, string action)
        {
            if (el == IntPtr.Zero || pre == null)
            {
                return null;
            }
            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (ReadOnlyEgressActions.Contains(actLow))
            {
                return null;
            }

            ActionPostElementState post = new ActionPostElementState();
            try
            {
                if (pre.HasBeforeValue && (actLow == "set_value" || StaticNonInteractiveControlTypes.Contains(pre.ElementControlType)))
                {
                    string afterVal;
                    if (TryReadElementValueFast(el, out afterVal))
                    {
                        post.HasAfterValue = true;
                        post.AfterValue = afterVal;
                    }
                }
                if (pre.BeforeToggleState >= 0)
                {
                    post.AfterToggleState = GetToggleStateSafe(el);
                }
                if (pre.BeforeSelectionState >= 0)
                {
                    bool dummySup;
                    post.AfterSelectionState = GetSelectionStateSafe(el, out dummySup);
                }
                if (StaticNonInteractiveControlTypes.Contains(pre.ElementControlType))
                {
                    post.AfterName = (UiaCom.GetElementName(el) ?? "").Trim();
                }
            }
            catch
            {
            }
            return post;
        }

        private static bool HasPrintableTypingText(string text, Dictionary<string, object> p)
        {
            if (string.IsNullOrEmpty(text)) return false;
            bool parseTokens = GetBoolParam(p, "parse_tokens", GetBoolParam(p, "parse_special_keys", false));
            if (HasModifierInParam(p, "ctrl") || HasModifierInParam(p, "alt") || HasModifierInParam(p, "win"))
            {
                return false;
            }
            if (parseTokens)
            {
                // Strip {...} key tokens to see if any literal text remains
                StringBuilder literal = new StringBuilder();
                bool inBrace = false;
                for (int i = 0; i < text.Length; i++)
                {
                    char c = text[i];
                    if (c == '{') { inBrace = true; continue; }
                    if (c == '}') { inBrace = false; continue; }
                    if (!inBrace && !char.IsControl(c)) literal.Append(c);
                }
                return literal.ToString().Trim().Length > 0;
            }
            for (int i = 0; i < text.Length; i++)
            {
                if (!char.IsControl(text[i]))
                {
                    return true;
                }
            }
            return false;
        }

        private static bool TypingMayReplaceSameLength(Dictionary<string, object> p)
        {
            if (p == null) return false;
            if (GetBoolParam(p, "clear_first", false)) return true;
            if (p.ContainsKey("keys") && p["keys"] != null)
            {
                return true;
            }
            return false;
        }

        private static string GetDialogDisplayTitle(Dictionary<string, object> dlgPayload)
        {
            if (dlgPayload == null) return "dialog";
            if (dlgPayload.ContainsKey("title") && dlgPayload["title"] != null)
            {
                string t = dlgPayload["title"].ToString().Trim();
                if (t.Length > 0) return t;
            }
            if (dlgPayload.ContainsKey("class_name") && dlgPayload["class_name"] != null)
            {
                string c = dlgPayload["class_name"].ToString().Trim();
                if (c.Length > 0) return c;
            }
            return "dialog";
        }

        internal void EnrichCloseVerificationGuards(
            Dictionary<string, object> res,
            IntPtr targetWindowHwnd,
            Dictionary<string, object> miniSnapFallback)
        {
            if (res == null || targetWindowHwnd == IntPtr.Zero) return;
            if (!NativeMethods.IsWindow(targetWindowHwnd) || !NativeMethods.IsWindowVisible(targetWindowHwnd))
            {
                return;
            }

            res.Remove("window_closed");
            res["window_still_open"] = true;

            Dictionary<string, object> dlgPayload = res.ContainsKey("blocking_dialog")
                ? (res["blocking_dialog"] as Dictionary<string, object>)
                : null;

            if (dlgPayload == null)
            {
                IntPtr dlgHwnd;
                IntPtr inWinDlgEl;
                List<IntPtr> preBtns;
                if (DetectBlockingModalDialog(targetWindowHwnd, true, out dlgHwnd, out inWinDlgEl, out preBtns))
                {
                    try
                    {
                        dlgPayload = BuildBlockingDialogPayload(dlgHwnd, inWinDlgEl, preBtns);
                    }
                    finally
                    {
                        ReleaseElementList(preBtns);
                        UiaCom.SafeRelease(ref inWinDlgEl);
                    }
                }
            }

            // Fallback: if Win11 WinUI ContentDialog sits deeper than BFS depth 3, build blocking_dialog from miniSnap
            if (dlgPayload == null && miniSnapFallback != null)
            {
                dlgPayload = BuildBlockingDialogFromMiniSnap(targetWindowHwnd, miniSnapFallback);
            }

            if (dlgPayload != null)
            {
                res["blocking_dialog"] = dlgPayload;
                res["pending_dialog_action"] = true;
                string dlgTitle = GetDialogDisplayTitle(dlgPayload);
                res["next_step_hint"] = string.Format(
                    CultureInfo.InvariantCulture,
                    "Finestra ancora aperta: gestisci la dialog '{0}' (es. clicca 'Non salvare' o 'Salva' dai ref_id allegati).",
                    dlgTitle);
            }
            else
            {
                res["next_step_hint"] = "Finestra ancora aperta dopo il tentativo di chiusura; verifica eventuali prompt interni con cu_inspect.";
            }
        }

        private static Dictionary<string, object> BuildBlockingDialogFromMiniSnap(IntPtr ownerHwnd, Dictionary<string, object> miniSnap)
        {
            if (miniSnap == null || !miniSnap.ContainsKey("nodes") || miniSnap["nodes"] == null)
            {
                return null;
            }
            IList rawNodes = miniSnap["nodes"] as IList;
            if (rawNodes == null || rawNodes.Count == 0) return null;

            bool hasStrong = false;
            List<Dictionary<string, object>> btns = new List<Dictionary<string, object>>();
            for (int i = 0; i < rawNodes.Count && btns.Count < 6; i++)
            {
                string line = rawNodes[i] != null ? rawNodes[i].ToString() : "";
                if (line.Length == 0) continue;
                string[] parts = line.Split('|');
                if (parts.Length < 3) continue;
                string refTok = parts[0].Trim();
                string roleTok = parts[1].Trim();
                string nameTok = parts[2].Trim();
                if (!string.Equals(roleTok, "Button", StringComparison.OrdinalIgnoreCase)) continue;
                if (refTok.Length == 0 || nameTok.Length == 0) continue;

                string lowName = NormalizeSearchText(nameTok);
                if (MatchesModalButtonName(lowName, FacilitatorStrongModalTokens))
                {
                    hasStrong = true;
                }
                if (MatchesModalButtonName(lowName, FacilitatorModalButtonTokens))
                {
                    Dictionary<string, object> bObj = new Dictionary<string, object>();
                    bObj["name"] = nameTok;
                    bObj["ref_id"] = refTok;
                    btns.Add(bObj);
                }
            }

            if (!hasStrong || btns.Count == 0)
            {
                return null;
            }

            Dictionary<string, object> payload = new Dictionary<string, object>();
            payload["hwnd"] = FormatHwnd(ownerHwnd);
            string winTitle = (NativeMethods.GetWindowTitle(ownerHwnd) ?? "").Trim();
            if (winTitle.Length > 0) payload["title"] = winTitle;
            payload["class_name"] = "ContentDialog";
            payload["buttons"] = btns;
            return payload;
        }

        internal void EvaluatePendingAndCoachGuards(
            Dictionary<string, object> res,
            ActionPreState pre,
            ActionPostElementState postEl,
            IntPtr targetHwnd,
            string action,
            Dictionary<string, object> p,
            string requestedValue,
            bool isBatch,
            bool batchHadSaveIntent)
        {
            if (res == null) return;
            bool ok = res.ContainsKey("ok") && res["ok"] is bool && (bool)res["ok"];
            if (!ok) return;

            string actLow = (action ?? "").Trim().ToLowerInvariant();
            if (!isBatch && ReadOnlyEgressActions.Contains(actLow))
            {
                return;
            }

            bool windowClosed = res.ContainsKey("window_closed") && res["window_closed"] is bool && (bool)res["window_closed"];
            bool targetCloaked = targetHwnd != IntPtr.Zero &&
                                 NativeMethods.IsWindow(targetHwnd) &&
                                 !NativeMethods.IsIconic(targetHwnd) &&
                                 NativeMethods.IsWindowCloaked(targetHwnd);
            bool targetAlive = targetHwnd != IntPtr.Zero &&
                               NativeMethods.IsWindow(targetHwnd) &&
                               NativeMethods.IsWindowVisible(targetHwnd) &&
                               !targetCloaked;
            bool isSaveIntent = isBatch ? batchHadSaveIntent : IsSaveIntentAction(actLow, p);

            // 1. Pending modal dialog detection & pending_dialog_action
            Dictionary<string, object> dlgPayload = res.ContainsKey("blocking_dialog")
                ? (res["blocking_dialog"] as Dictionary<string, object>)
                : null;

            if (dlgPayload == null && targetAlive && !windowClosed &&
                (isSaveIntent || isBatch || actLow == "physical_type" || actLow == "invoke" || actLow == "click" || actLow == "close_window"))
            {
                bool hadUnsavedBefore = pre != null && TitleHasUnsavedMarker(pre.BeforeTitle);
                int maxDialogPolls = isSaveIntent ? 10 : 1;
                for (int dp = 0; dp < maxDialogPolls; dp++)
                {
                    IntPtr dlgHwnd;
                    IntPtr inWinDlgEl;
                    List<IntPtr> preBtns;
                    bool allowInWin = (dp == 0 || dp == maxDialogPolls - 1) &&
                                      (isSaveIntent || actLow == "close_window" || actLow == "physical_type");
                    if (DetectBlockingModalDialog(targetHwnd, allowInWin, out dlgHwnd, out inWinDlgEl, out preBtns))
                    {
                        try
                        {
                            dlgPayload = BuildBlockingDialogPayload(dlgHwnd, inWinDlgEl, preBtns);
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
                        break;
                    }
                    if (dp + 1 < maxDialogPolls)
                    {
                        string pollTitle = (NativeMethods.GetWindowTitle(targetHwnd) ?? "").Trim();
                        bool stillDirty = TitleHasUnsavedMarker(pollTitle);
                        if (hadUnsavedBefore && !stillDirty)
                        {
                            break;
                        }
                        if (!hadUnsavedBefore && !stillDirty && dp >= 2)
                        {
                            break;
                        }
                        Thread.Sleep(50);
                    }
                }
            }

            bool hasPendingDialog = (dlgPayload != null);
            if (hasPendingDialog)
            {
                res["pending_dialog_action"] = true;
                if (!res.ContainsKey("next_step_hint"))
                {
                    string dlgTitle = GetDialogDisplayTitle(dlgPayload);
                    res["next_step_hint"] = string.Format(
                        CultureInfo.InvariantCulture,
                        "Azione NON ancora completata: gestisci prima la dialog '{0}' usando i ref_id allegati in blocking_dialog.",
                        dlgTitle);
                }
            }

            // 2. still_unsaved detection for Save-intent actions
            if (isSaveIntent && targetAlive && !windowClosed)
            {
                string afterTitle = (NativeMethods.GetWindowTitle(targetHwnd) ?? "").Trim();
                if (TitleHasUnsavedMarker(afterTitle))
                {
                    res["still_unsaved"] = true;
                    if (hasPendingDialog)
                    {
                        string dlgTitle = GetDialogDisplayTitle(dlgPayload);
                        res["next_step_hint"] = string.Format(
                            CultureInfo.InvariantCulture,
                            "Salvataggio NON ancora completato (titolo ancora con '*'): gestisci la dialog '{0}' usando i ref_id in blocking_dialog.",
                            dlgTitle);
                    }
                    else
                    {
                        res["next_step_hint"] = "Salvataggio NON recepito: il titolo mostra ancora modifiche non salvate ('*'). Verifica il focus o salva tramite menu File -> Salva.";
                    }
                }
            }

            // 3. Universal Zero-False-Positive No-Op Detector
            if (windowClosed || (targetHwnd != IntPtr.Zero && !targetAlive))
            {
                // Target window/popup closed or hidden during/after action (e.g., WinUI flyout auto-close -> z_order=-1):
                // never emit contradictory no_visible_change / coaching_hint.
                if (res.ContainsKey("no_visible_change"))
                {
                    res.Remove("no_visible_change");
                }
                if (res.ContainsKey("coaching_hint"))
                {
                    res.Remove("coaching_hint");
                }
                return;
            }
            if (isBatch || pre == null || hasPendingDialog)
            {
                return;
            }
            if (res.ContainsKey("window_still_open") && res["window_still_open"] is bool && (bool)res["window_still_open"])
            {
                return;
            }

            // If set_value already flagged no_visible_change earlier, ensure coaching_hint is populated too
            if (res.ContainsKey("no_visible_change") && res["no_visible_change"] is bool && (bool)res["no_visible_change"])
            {
                if (!res.ContainsKey("coaching_hint"))
                {
                    res["coaching_hint"] = "set_value non ha modificato il valore del controllo; verifica se e in sola lettura o usa click + physical_type.";
                }
                return;
            }

            bool popupSpawned = res.ContainsKey("spawned_windows") && res["spawned_windows"] is ICollection && ((ICollection)res["spawned_windows"]).Count > 0;
            if (popupSpawned)
            {
                return;
            }

            string curTitle = (targetHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetHwnd))
                ? (NativeMethods.GetWindowTitle(targetHwnd) ?? "").Trim()
                : "";
            bool titleChanged = !string.IsNullOrEmpty(pre.BeforeTitle) && !string.Equals(pre.BeforeTitle, curTitle, StringComparison.Ordinal);
            if (titleChanged)
            {
                return;
            }

            bool pidWindowsChanged = false;
            if (pre.TargetPid != 0)
            {
                int afterCount;
                ulong afterHash;
                ComputeSamePidVisibleWindowSignature(pre.TargetPid, out afterCount, out afterHash);
                pidWindowsChanged = (afterCount != pre.SamePidVisibleWindowCount || afterHash != pre.SamePidVisibleWindowHash);
            }
            if (pidWindowsChanged)
            {
                return;
            }

            // Case 1: set_value unchanged and != requestedValue
            if (actLow == "set_value" && !string.IsNullOrEmpty(requestedValue) && pre.HasBeforeValue && postEl != null && postEl.HasAfterValue)
            {
                if (postEl.AfterValue != null &&
                    string.Equals(postEl.AfterValue, pre.BeforeValue, StringComparison.Ordinal) &&
                    !string.Equals(postEl.AfterValue, requestedValue, StringComparison.Ordinal))
                {
                    res["no_visible_change"] = true;
                    res["coaching_hint"] = "set_value non ha modificato il valore del controllo; verifica focus/read-only o usa click + physical_type.";
                    return;
                }
            }

            // Case 2: toggle / select with identical verifiable pattern state
            // Skip transient WinUI menus/flyouts where ToggleButton closes the flyout before UIA reflects ToggleState synchronously.
            if (actLow == "toggle" && !IsTransientMenuOrPopupWindow(targetHwnd) && pre.BeforeToggleState >= 0 && postEl != null && postEl.AfterToggleState >= 0)
            {
                if (postEl.AfterToggleState == pre.BeforeToggleState)
                {
                    res["no_visible_change"] = true;
                    res["coaching_hint"] = "Lo stato Toggle del controllo non e cambiato; verifica che il controllo sia abilitato o usa physical_click.";
                    return;
                }
            }
            if ((actLow == "select" || actLow == "add_to_selection" || actLow == "remove_from_selection") &&
                pre.BeforeSelectionState >= 0 && postEl != null && postEl.AfterSelectionState >= 0)
            {
                if (postEl.AfterSelectionState == pre.BeforeSelectionState)
                {
                    res["no_visible_change"] = true;
                    res["coaching_hint"] = "Lo stato di selezione del controllo non e cambiato; verifica se era gia selezionato o non interagibile.";
                    return;
                }
            }

            // Case 3: click / invoke on explicitly disabled OR static non-interactive control OR CheckBox with unchanged toggle
            if ((actLow == "invoke" || actLow == "click" || actLow == "win32_click" || actLow == "msaa_default_action") && pre.HasElementSnapshot)
            {
                if (!pre.ElementIsEnabled)
                {
                    res["no_visible_change"] = true;
                    res["coaching_hint"] = "Controllo disabilitato (IsEnabled=false): il click non ha prodotto effetti visibili.";
                    return;
                }

                if (StaticNonInteractiveControlTypes.Contains(pre.ElementControlType) &&
                    !pre.SupportsToggle && !pre.SupportsSelection)
                {
                    bool elStateChanged = false;
                    if (postEl != null)
                    {
                        if (pre.HasBeforeValue && postEl.HasAfterValue && !string.Equals(pre.BeforeValue, postEl.AfterValue, StringComparison.Ordinal))
                        {
                            elStateChanged = true;
                        }
                        if (!string.IsNullOrEmpty(pre.ElementName) && postEl.AfterName != null && !string.Equals(pre.ElementName, postEl.AfterName, StringComparison.Ordinal))
                        {
                            elStateChanged = true;
                        }
                    }
                    if (!elStateChanged)
                    {
                        string roleName = UiaCom.ControlTypeIdToRole(pre.ElementControlType);
                        res["no_visible_change"] = true;
                        res["coaching_hint"] = string.Format(
                            CultureInfo.InvariantCulture,
                            "Controllo statico/non-interattivo ({0}): il click non ha prodotto effetti visibili. Verifica il controllo target corretto con cu_inspect.",
                            roleName);
                        return;
                    }
                }

                if (pre.ElementControlType == 50002 && pre.BeforeToggleState >= 0 && postEl != null && postEl.AfterToggleState == pre.BeforeToggleState)
                {
                    res["no_visible_change"] = true;
                    res["coaching_hint"] = "CheckBox cliccata ma ToggleState invariato: prova action:'toggle' o physical_click.";
                    return;
                }
            }

            // Case 4: type_text / physical_type with non-empty printable text where EditTextLength stayed identical
            if ((actLow == "type_text" || actLow == "physical_type" || actLow == "send_keys_post") &&
                pre.EditChildHwnd != IntPtr.Zero &&
                pre.BeforeEditTextLength >= 0 &&
                HasPrintableTypingText(requestedValue, p))
            {
                int afterLen = QueryWin32TextLengthFast(pre.EditChildHwnd);
                if (afterLen == pre.BeforeEditTextLength)
                {
                    // Brief 25ms settle retry to prevent false positives on async message queues
                    Thread.Sleep(25);
                    afterLen = QueryWin32TextLengthFast(pre.EditChildHwnd);
                }

                if (afterLen >= 0 && afterLen == pre.BeforeEditTextLength)
                {
                    bool textUnchanged = true;
                    if (afterLen > 0 && afterLen <= 2048 && pre.HasBeforeValue && TypingMayReplaceSameLength(p))
                    {
                        string afterTxt = NativeMethods.GetControlWin32Text(pre.EditChildHwnd);
                        if (!string.Equals(afterTxt, pre.BeforeValue, StringComparison.Ordinal))
                        {
                            textUnchanged = false;
                        }
                    }
                    if (textUnchanged)
                    {
                        res["no_visible_change"] = true;
                        res["coaching_hint"] = "Il testo nel campo di input non e cambiato dopo la digitazione; verifica il focus del campo o usa physical_click sul campo prima di scrivere.";
                        return;
                    }
                }
            }
        }

        // ====================================================================
        // C. Actionable Reality Snapshot (< 600 bytes) for expect / wait_* failures
        // ====================================================================
        private static string TruncateCompactText(string s, int maxLen)
        {
            if (string.IsNullOrEmpty(s)) return "";
            string clean = s.Replace("\r\n", " ").Replace('\r', ' ').Replace('\n', ' ').Trim();
            if (clean.Length <= maxLen) return clean;
            if (maxLen <= 3) return clean.Substring(0, maxLen);
            return clean.Substring(0, maxLen - 1) + "~";
        }

        private List<Dictionary<string, object>> CollectCompactActiveDialogs(IntPtr hwnd, int maxDialogs, int maxButtonsPerDialog, int maxTitleLen, int maxBtnLen)
        {
            List<Dictionary<string, object>> dialogs = new List<Dictionary<string, object>>();
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return dialogs;

            HashSet<long> seenHwnds = new HashSet<long>();

            // 1. Primary blocking modal dialog (includes WinUI in-window ContentDialog)
            IntPtr dlgHwnd;
            IntPtr inWinEl;
            List<IntPtr> preBtns;
            if (DetectBlockingModalDialog(hwnd, true, out dlgHwnd, out inWinEl, out preBtns))
            {
                try
                {
                    Dictionary<string, object> fullDlg = BuildBlockingDialogPayload(dlgHwnd, inWinEl, preBtns);
                    if (fullDlg != null)
                    {
                        Dictionary<string, object> compactDlg = CompactDialogForReality(fullDlg, maxButtonsPerDialog, maxTitleLen, maxBtnLen);
                        if (compactDlg != null)
                        {
                            dialogs.Add(compactDlg);
                            seenHwnds.Add(dlgHwnd.ToInt64());
                        }
                    }
                }
                finally
                {
                    ReleaseElementList(preBtns);
                    UiaCom.SafeRelease(ref inWinEl);
                }
            }

            // 2. Any additional same-PID visible modal/popup window (up to maxDialogs)
            if (dialogs.Count < maxDialogs)
            {
                uint pid = 0;
                NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
                if (pid != 0)
                {
                    List<IntPtr> extraPopupHwnds = new List<IntPtr>();
                    EnumInteractiveWindows(delegate(IntPtr h, IntPtr lParam)
                    {
                        if (h == hwnd || seenHwnds.Contains(h.ToInt64())) return true;
                        if (!NativeMethods.IsWindowVisible(h) || NativeMethods.IsWindowCloaked(h)) return true;
                        uint wPid = 0;
                        NativeMethods.GetWindowThreadProcessId(h, out wPid);
                        if (wPid != pid) return true;
                        string cls = NativeMethods.GetWindowClass(h) ?? "";
                        if (OutputHygieneExcludedClasses.Contains(cls)) return true;
                        IntPtr owner = NativeMethods.GetWindow(h, NativeMethods.GW_OWNER);
                        if (owner == hwnd || IsModalPopupClass(cls))
                        {
                            extraPopupHwnds.Add(h);
                            if (extraPopupHwnds.Count >= maxDialogs) return false;
                        }
                        return true;
                    });

                    for (int i = 0; i < extraPopupHwnds.Count && dialogs.Count < maxDialogs; i++)
                    {
                        if (!IsWindowRealBlockingModalPopup(extraPopupHwnds[i], hwnd, null))
                        {
                            continue;
                        }
                        Dictionary<string, object> fullDlg = BuildBlockingDialogPayload(extraPopupHwnds[i], IntPtr.Zero, null);
                        if (fullDlg != null)
                        {
                            Dictionary<string, object> compactDlg = CompactDialogForReality(fullDlg, maxButtonsPerDialog, maxTitleLen, maxBtnLen);
                            if (compactDlg != null)
                            {
                                dialogs.Add(compactDlg);
                            }
                        }
                    }
                }
            }

            return dialogs;
        }

        private static Dictionary<string, object> CompactDialogForReality(
            Dictionary<string, object> fullDlg,
            int maxButtons,
            int maxTitleLen,
            int maxBtnLen)
        {
            if (fullDlg == null) return null;
            Dictionary<string, object> d = new Dictionary<string, object>();
            if (fullDlg.ContainsKey("hwnd") && fullDlg["hwnd"] != null)
            {
                string hs = fullDlg["hwnd"].ToString();
                if (hs.Length > 0) d["hwnd"] = hs;
            }
            if (fullDlg.ContainsKey("title") && fullDlg["title"] != null)
            {
                string t = TruncateCompactText(fullDlg["title"].ToString(), maxTitleLen);
                if (t.Length > 0) d["title"] = t;
            }
            if (fullDlg.ContainsKey("buttons") && fullDlg["buttons"] is IList)
            {
                IList rawBtns = (IList)fullDlg["buttons"];
                List<Dictionary<string, object>> compactBtns = new List<Dictionary<string, object>>();
                for (int i = 0; i < rawBtns.Count && compactBtns.Count < maxButtons; i++)
                {
                    Dictionary<string, object> b = rawBtns[i] as Dictionary<string, object>;
                    if (b == null) continue;
                    string bn = b.ContainsKey("name") && b["name"] != null ? TruncateCompactText(b["name"].ToString(), maxBtnLen) : "";
                    string br = b.ContainsKey("ref_id") && b["ref_id"] != null ? b["ref_id"].ToString().Trim() : "";
                    if (bn.Length > 0 && br.Length > 0)
                    {
                        Dictionary<string, object> cb = new Dictionary<string, object>();
                        cb["name"] = bn;
                        cb["ref_id"] = br;
                        compactBtns.Add(cb);
                    }
                }
                if (compactBtns.Count > 0)
                {
                    d["buttons"] = compactBtns;
                }
            }
            return d.Count > 0 ? d : null;
        }

        private List<Dictionary<string, object>> CollectClosestElementsForReality(
            IntPtr hwnd,
            string requestedSelector,
            string requestedRole,
            string requestedAutoId,
            int maxElements,
            int maxTextLen)
        {
            List<Dictionary<string, object>> result = new List<Dictionary<string, object>>();
            if (hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd) || maxElements <= 0)
            {
                return result;
            }

            SnapshotSession session = null;
            for (int i = _snapshots.Count - 1; i >= 0; i--)
            {
                if (_snapshots[i] != null && _snapshots[i].WindowHwnd == hwnd && _snapshots[i].Entries.Count > 0)
                {
                    session = _snapshots[i];
                    break;
                }
            }

            if (session == null)
            {
                try
                {
                    Dictionary<string, object> mini = new Dictionary<string, object>();
                    mini["hwnd"] = FormatHwnd(hwnd);
                    mini["interactive_only"] = true;
                    mini["compact"] = true;
                    mini["diff"] = false;
                    mini["max_nodes"] = 40;
                    mini["max_bytes"] = 3072;
                    mini["auto_restore_minimized"] = false;
                    HandleSnapshot(mini);
                    for (int i = _snapshots.Count - 1; i >= 0; i--)
                    {
                        if (_snapshots[i] != null && _snapshots[i].WindowHwnd == hwnd && _snapshots[i].Entries.Count > 0)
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

            if (session == null || session.Entries.Count == 0)
            {
                return result;
            }

            string qNorm = NormalizeSearchText((requestedSelector ?? "").Replace('_', ' '));
            string qStripped = StripNaturalTargetPrefix(qNorm);
            List<string> qBilingual = ExpandBilingualSearchTerms(requestedSelector ?? "");
            string rNorm = (requestedRole ?? "").Trim().ToLowerInvariant();
            string aNorm = NormalizeSearchText(requestedAutoId ?? "");
            string[] tokens = qNorm.Split(new char[] { ' ', '_', '-', '|', ':', '/' }, StringSplitOptions.RemoveEmptyEntries);

            List<KeyValuePair<int, CachedElementEntry>> scored = new List<KeyValuePair<int, CachedElementEntry>>();
            List<CachedElementEntry> fallbackInteractive = new List<CachedElementEntry>();

            for (int i = 0; i < session.Entries.Count; i++)
            {
                CachedElementEntry e = session.Entries[i];
                if (e == null || string.IsNullOrEmpty(e.RefId)) continue;

                bool isInter = !string.IsNullOrEmpty(e.Role) && InteractiveRoleNames.Contains(e.Role);
                if (isInter && fallbackInteractive.Count < maxElements * 2)
                {
                    fallbackInteractive.Add(e);
                }

                string hName = NormalizeSearchText(e.Name ?? "");
                string hAid = NormalizeSearchText(e.AutomationId ?? "");
                string hRef = NormalizeSearchText(e.RefId ?? "");
                string hRole = (e.Role ?? "").ToLowerInvariant();

                int score = 0;
                if (qNorm.Length > 0)
                {
                    if (hName.IndexOf(qNorm, StringComparison.Ordinal) >= 0) score += 12;
                    if (qStripped.Length > 0 && hName.IndexOf(qStripped, StringComparison.Ordinal) >= 0) score += 10;
                    if (hRef.IndexOf(qNorm, StringComparison.Ordinal) >= 0) score += 8;
                    for (int bi = 0; bi < qBilingual.Count; bi++)
                    {
                        string bt = qBilingual[bi];
                        if (bt.Length >= 2 && hName.IndexOf(bt, StringComparison.Ordinal) >= 0) score += 9;
                    }
                    for (int ti = 0; ti < tokens.Length; ti++)
                    {
                        string tok = tokens[ti];
                        if (tok.Length < 2) continue;
                        if (hName.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 4;
                        if (hAid.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 3;
                        if (hRef.IndexOf(tok, StringComparison.Ordinal) >= 0) score += 2;
                    }
                }
                if (aNorm.Length > 0 && hAid.IndexOf(aNorm, StringComparison.Ordinal) >= 0) score += 12;
                if (rNorm.Length > 0 && string.Equals(hRole, rNorm, StringComparison.Ordinal)) score += 5;

                if (score > 0)
                {
                    scored.Add(new KeyValuePair<int, CachedElementEntry>(score, e));
                }
            }

            scored.Sort(delegate(KeyValuePair<int, CachedElementEntry> a, KeyValuePair<int, CachedElementEntry> b)
            {
                return b.Key.CompareTo(a.Key);
            });

            List<CachedElementEntry> winners = new List<CachedElementEntry>();
            HashSet<string> seenRefs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < scored.Count && winners.Count < maxElements; i++)
            {
                if (seenRefs.Add(scored[i].Value.RefId))
                {
                    winners.Add(scored[i].Value);
                }
            }
            for (int i = 0; i < fallbackInteractive.Count && winners.Count < maxElements; i++)
            {
                if (seenRefs.Add(fallbackInteractive[i].RefId))
                {
                    winners.Add(fallbackInteractive[i]);
                }
            }
            for (int i = 0; i < session.Entries.Count && winners.Count < maxElements; i++)
            {
                CachedElementEntry e = session.Entries[i];
                if (e != null && !string.IsNullOrEmpty(e.RefId) && seenRefs.Add(e.RefId))
                {
                    winners.Add(e);
                }
            }

            for (int i = 0; i < winners.Count; i++)
            {
                CachedElementEntry e = winners[i];
                Dictionary<string, object> item = new Dictionary<string, object>();
                item["ref_id"] = e.RefId;
                if (!string.IsNullOrEmpty(e.Role))
                {
                    item["role"] = e.Role;
                }
                string nm = TruncateCompactText(e.Name ?? "", maxTextLen);
                if (nm.Length > 0)
                {
                    item["name"] = nm;
                }
                if (e.ElementPtr != IntPtr.Zero)
                {
                    string val = null;
                    try { val = UiaCom.ValueGetCurrentValue(e.ElementPtr); } catch { val = null; }
                    string valClean = TruncateCompactText(val ?? "", maxTextLen);
                    if (valClean.Length > 0)
                    {
                        item["val"] = valClean;
                    }
                }
                result.Add(item);
            }

            return result;
        }

        private List<string> CollectCompactAvailableWindows(int maxCount, int maxTitleLen)
        {
            List<string> outList = new List<string>();
            List<Dictionary<string, object>> wins = BuildTopAvailableWindows(maxCount);
            if (wins == null) return outList;
            for (int i = 0; i < wins.Count && outList.Count < maxCount; i++)
            {
                Dictionary<string, object> w = wins[i];
                string h = w.ContainsKey("hwnd") && w["hwnd"] != null ? w["hwnd"].ToString() : "";
                string pr = w.ContainsKey("process") && w["process"] != null ? ShortProcName(w["process"].ToString()) : "";
                string tt = w.ContainsKey("title") && w["title"] != null ? TruncateCompactText(w["title"].ToString(), maxTitleLen) : "";
                if (h.Length > 0)
                {
                    outList.Add(h + "|" + pr + "|" + tt);
                }
            }
            return outList;
        }

        private static int MeasureRealityJsonBytes(Dictionary<string, object> snap)
        {
            try
            {
                string json = RealityBudgetSerializer.Serialize(snap);
                return Encoding.UTF8.GetByteCount(json);
            }
            catch
            {
                return 0;
            }
        }

        private static void TruncateDictField(Dictionary<string, object> d, string key, int maxLen)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return;
            string v = TruncateCompactText(d[key].ToString(), maxLen);
            if (v.Length > 0) d[key] = v;
            else d.Remove(key);
        }

        private static void EnforceRealitySnapshotByteBudget(Dictionary<string, object> snap, int maxBytes)
        {
            if (snap == null) return;
            if (MeasureRealityJsonBytes(snap) <= maxBytes) return;

            // Step 1: Trim closest_elements to 2 and shorten name/val to 24 chars
            List<Dictionary<string, object>> els = snap.ContainsKey("closest_elements")
                ? (snap["closest_elements"] as List<Dictionary<string, object>>)
                : null;
            if (els != null)
            {
                while (els.Count > 2) els.RemoveAt(els.Count - 1);
                for (int i = 0; i < els.Count; i++)
                {
                    TruncateDictField(els[i], "name", 24);
                    TruncateDictField(els[i], "val", 20);
                }
                if (els.Count == 0) snap.Remove("closest_elements");
            }
            if (MeasureRealityJsonBytes(snap) <= maxBytes) return;

            // Step 2: Trim window_title / active_dialogs
            TruncateDictField(snap, "window_title", 35);
            List<Dictionary<string, object>> dlgs = snap.ContainsKey("active_dialogs")
                ? (snap["active_dialogs"] as List<Dictionary<string, object>>)
                : null;
            if (dlgs != null)
            {
                while (dlgs.Count > 1) dlgs.RemoveAt(dlgs.Count - 1);
                for (int i = 0; i < dlgs.Count; i++)
                {
                    TruncateDictField(dlgs[i], "title", 24);
                    List<Dictionary<string, object>> btns = dlgs[i].ContainsKey("buttons")
                        ? (dlgs[i]["buttons"] as List<Dictionary<string, object>>)
                        : null;
                    if (btns != null)
                    {
                        while (btns.Count > 2) btns.RemoveAt(btns.Count - 1);
                        for (int b = 0; b < btns.Count; b++)
                        {
                            TruncateDictField(btns[b], "name", 20);
                        }
                    }
                }
            }
            if (MeasureRealityJsonBytes(snap) <= maxBytes) return;

            // Step 3: Reduce closest_elements to 1 (drop val) & available_windows to 2
            if (els != null)
            {
                while (els.Count > 1) els.RemoveAt(els.Count - 1);
                for (int i = 0; i < els.Count; i++)
                {
                    els[i].Remove("val");
                    TruncateDictField(els[i], "name", 18);
                }
            }
            List<string> avail = snap.ContainsKey("available_windows")
                ? (snap["available_windows"] as List<string>)
                : null;
            if (avail != null)
            {
                while (avail.Count > 2) avail.RemoveAt(avail.Count - 1);
                for (int i = 0; i < avail.Count; i++)
                {
                    avail[i] = TruncateCompactText(avail[i], 36);
                }
            }
            if (MeasureRealityJsonBytes(snap) <= maxBytes) return;

            // Step 4: Drop closest_elements if still over budget
            snap.Remove("closest_elements");
            if (MeasureRealityJsonBytes(snap) <= maxBytes) return;

            // Step 5: Final hard trim
            snap.Remove("available_windows");
            TruncateDictField(snap, "window_title", 28);
            TruncateDictField(snap, "window_class", 24);
        }

        internal Dictionary<string, object> BuildCompactRealitySnapshot(
            IntPtr hwnd,
            string requestedSelector,
            string requestedRole,
            string requestedAutoId)
        {
            return BuildCompactRealitySnapshot(hwnd, requestedSelector, requestedRole, requestedAutoId, true, false);
        }

        internal Dictionary<string, object> BuildCompactRealitySnapshot(
            IntPtr hwnd,
            string requestedSelector,
            string requestedRole,
            string requestedAutoId,
            bool includeClosestElements,
            bool includeAvailableWindows)
        {
            Dictionary<string, object> snap = new Dictionary<string, object>();
            bool alive = hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd) && NativeMethods.IsWindowVisible(hwnd);
            snap["window_alive"] = alive;

            if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd))
            {
                string title = TruncateCompactText(NativeMethods.GetWindowTitle(hwnd) ?? "", 60);
                if (title.Length > 0)
                {
                    snap["window_title"] = title;
                }
                string cls = TruncateCompactText(NativeMethods.GetWindowClass(hwnd) ?? "", 40);
                if (cls.Length > 0)
                {
                    snap["window_class"] = cls;
                }
            }

            if (alive)
            {
                List<Dictionary<string, object>> dlgs = CollectCompactActiveDialogs(hwnd, 2, 3, 40, 28);
                if (dlgs.Count > 0)
                {
                    snap["active_dialogs"] = dlgs;
                }

                if (includeClosestElements)
                {
                    List<Dictionary<string, object>> closest = CollectClosestElementsForReality(
                        hwnd,
                        requestedSelector,
                        requestedRole,
                        requestedAutoId,
                        3,
                        40);
                    if (closest.Count > 0)
                    {
                        snap["closest_elements"] = closest;
                    }
                }
            }

            if (includeAvailableWindows && (!alive || (!snap.ContainsKey("active_dialogs") && !includeClosestElements)))
            {
                List<string> avail = CollectCompactAvailableWindows(3, 28);
                if (avail.Count > 0)
                {
                    snap["available_windows"] = avail;
                }
            }

            EnforceRealitySnapshotByteBudget(snap, 580);
            return snap;
        }
    }
}
