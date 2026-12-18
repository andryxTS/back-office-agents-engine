// ============================================================================
// Module 4/9: Interop/UiaCom.cs
// UIAutomationCore.dll COM VTable Wrapper, DpiHelper & InteractiveDesktopScope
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
    // Native UIAutomationCore.dll COM VTable Wrapper
    // Verified against Windows 10/11 SDK UIAutomationClient.h / TLB
    // ========================================================================
    internal static class UiaCom
    {
        public static readonly Guid CLSID_CUIAutomation8 = new Guid("e22ad333-b25f-460c-83d0-0581107395c9");
        public static readonly Guid CLSID_CUIAutomation = new Guid("ff48dba4-60ef-4201-aa87-54103eef594e");
        public static readonly Guid IID_IUIAutomation2 = new Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a");
        public static readonly Guid IID_IUIAutomation = new Guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee");

        // TreeScope enum
        public const int TreeScope_Element = 1;
        public const int TreeScope_Children = 2;
        public const int TreeScope_Descendants = 4;
        public const int TreeScope_Subtree = 7;

        // Pattern IDs
        public const int UIA_InvokePatternId = 10000;
        public const int UIA_SelectionPatternId = 10001;
        public const int UIA_ValuePatternId = 10002;
        public const int UIA_RangeValuePatternId = 10003;
        public const int UIA_ScrollPatternId = 10004;
        public const int UIA_ExpandCollapsePatternId = 10005;
        public const int UIA_GridPatternId = 10006;
        public const int UIA_GridItemPatternId = 10007;
        public const int UIA_SelectionItemPatternId = 10010;
        public const int UIA_TablePatternId = 10012;
        public const int UIA_TableItemPatternId = 10013;
        public const int UIA_TogglePatternId = 10015;
        public const int UIA_LegacyIAccessiblePatternId = 10018;

        // Property IDs
        public const int UIA_BoundingRectanglePropertyId = 30001;
        public const int UIA_ProcessIdPropertyId = 30002;
        public const int UIA_ControlTypePropertyId = 30003;
        public const int UIA_NamePropertyId = 30005;
        public const int UIA_IsKeyboardFocusablePropertyId = 30009;
        public const int UIA_IsEnabledPropertyId = 30010;
        public const int UIA_AutomationIdPropertyId = 30011;
        public const int UIA_ClassNamePropertyId = 30012;
        public const int UIA_HelpTextPropertyId = 30013;
        public const int UIA_LabeledByPropertyId = 30018;
        public const int UIA_NativeWindowHandlePropertyId = 30020;
        public const int UIA_IsOffscreenPropertyId = 30022;

        // AutomationElementMode enum
        public const int AutomationElementMode_Full = 1;

        // ControlType IDs
        public const int UIA_EditControlTypeId = 50004;
        public const int UIA_TabItemControlTypeId = 50019;
        public const int UIA_DocumentControlTypeId = 50030;

        // ScrollAmount enum
        public const int ScrollAmount_LargeDecrement = 0;
        public const int ScrollAmount_SmallDecrement = 1;
        public const int ScrollAmount_NoAmount = 2;
        public const int ScrollAmount_LargeIncrement = 3;
        public const int ScrollAmount_SmallIncrement = 4;

        // --- Delegate Definitions for VTable Slots ---
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetPtrDelegate(IntPtr self, out IntPtr result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetIntDelegate(IntPtr self, out int result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetUIntDelegate(IntPtr self, out uint result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetDoubleDelegate(IntPtr self, out double result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int PutIntDelegate(IntPtr self, int val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int ActionOnlyDelegate(IntPtr self);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int PtrInPtrOutDelegate(IntPtr self, IntPtr arg1, out IntPtr result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int PtrPtrInPtrOutDelegate(IntPtr self, IntPtr arg1, IntPtr arg2, out IntPtr result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int AddIdDelegate(IntPtr self, int id);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetCurrentPropertyValueDelegate(
            IntPtr self,
            int propertyId,
            [MarshalAs(UnmanagedType.Struct)] out object retVal);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int ElementFromPointDelegate(
            IntPtr self,
            NativeMethods.POINT pt,
            out IntPtr element);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int CreatePropertyConditionDelegate(
            IntPtr self,
            int propertyId,
            [In, MarshalAs(UnmanagedType.Struct)] object value,
            out IntPtr newCondition);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int CreateBinaryConditionDelegate(
            IntPtr self,
            IntPtr cond1,
            IntPtr cond2,
            out IntPtr newCondition);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int FindElementsDelegate(
            IntPtr self,
            int scope,
            IntPtr condition,
            out IntPtr found);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetCurrentPatternDelegate(
            IntPtr self,
            int patternId,
            out IntPtr patternObject);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetBoundingRectDelegate(
            IntPtr self,
            out NativeMethods.RECT rect);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GetArrayElementDelegate(
            IntPtr self,
            int index,
            out IntPtr element);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int SetBstrValueDelegate(IntPtr self, IntPtr bstrVal);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int SetLpwstrValueDelegate(
            IntPtr self,
            [MarshalAs(UnmanagedType.LPWStr)] string val);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int GridGetItemDelegate(
            IntPtr self,
            int row,
            int column,
            out IntPtr element);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int ScrollDelegate(
            IntPtr self,
            int horizontalAmount,
            int verticalAmount);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        public delegate int SetScrollPercentDelegate(
            IntPtr self,
            double horizontalPercent,
            double verticalPercent);

        public static T GetVtableDelegate<T>(IntPtr comObj, int slot) where T : class
        {
            IntPtr vtable = Marshal.ReadIntPtr(comObj);
            IntPtr fnPtr = Marshal.ReadIntPtr(vtable, slot * IntPtr.Size);
            return Marshal.GetDelegateForFunctionPointer(fnPtr, typeof(T)) as T;
        }

        public static void SafeRelease(ref IntPtr comPtr)
        {
            if (comPtr != IntPtr.Zero)
            {
                try
                {
                    Marshal.Release(comPtr);
                }
                catch
                {
                }
                comPtr = IntPtr.Zero;
            }
        }

        public static string ReadBstrAndFree(IntPtr bstr)
        {
            if (bstr == IntPtr.Zero) return "";
            try
            {
                string s = Marshal.PtrToStringBSTR(bstr);
                return s ?? "";
            }
            finally
            {
                NativeMethods.SysFreeString(bstr);
            }
        }

        // --- IUIAutomation / IUIAutomation2 Helpers ---
        // Slot 5: GetRootElement
        public static IntPtr GetRootElement(IntPtr uia)
        {
            IntPtr root = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(uia, 5)(uia, out root);
            return hr == 0 ? root : IntPtr.Zero;
        }

        // Slot 6: ElementFromHandle
        public static IntPtr ElementFromHandle(IntPtr uia, IntPtr hwnd)
        {
            IntPtr el = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrInPtrOutDelegate>(uia, 6)(uia, hwnd, out el);
            return hr == 0 ? el : IntPtr.Zero;
        }

        // Slot 10: ElementFromHandleBuildCache
        public static IntPtr ElementFromHandleBuildCache(IntPtr uia, IntPtr hwnd, IntPtr cacheReq)
        {
            if (cacheReq == IntPtr.Zero) return ElementFromHandle(uia, hwnd);
            IntPtr el = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrPtrInPtrOutDelegate>(uia, 10)(uia, hwnd, cacheReq, out el);
            return hr == 0 ? el : IntPtr.Zero;
        }

        // Slot 20: CreateCacheRequest
        public static IntPtr CreateCacheRequest(IntPtr uia)
        {
            IntPtr req = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(uia, 20)(uia, out req);
            return hr == 0 ? req : IntPtr.Zero;
        }

        // IUIAutomationCacheRequest Slot 3: AddProperty
        public static bool CacheRequestAddProperty(IntPtr cacheReq, int propId)
        {
            if (cacheReq == IntPtr.Zero) return false;
            int hr = GetVtableDelegate<AddIdDelegate>(cacheReq, 3)(cacheReq, propId);
            return hr == 0;
        }

        // IUIAutomationCacheRequest Slot 7: put_TreeScope
        public static bool CacheRequestPutTreeScope(IntPtr cacheReq, int scope)
        {
            if (cacheReq == IntPtr.Zero) return false;
            int hr = GetVtableDelegate<PutIntDelegate>(cacheReq, 7)(cacheReq, scope);
            return hr == 0;
        }

        // IUIAutomationCacheRequest Slot 11: put_AutomationElementMode
        public static bool CacheRequestPutAutomationElementMode(IntPtr cacheReq, int mode)
        {
            if (cacheReq == IntPtr.Zero) return false;
            int hr = GetVtableDelegate<PutIntDelegate>(cacheReq, 11)(cacheReq, mode);
            return hr == 0;
        }

        public static IntPtr CreateSnapshotCacheRequest(IntPtr uia)
        {
            if (uia == IntPtr.Zero) return IntPtr.Zero;
            IntPtr req = CreateCacheRequest(uia);
            if (req == IntPtr.Zero) return IntPtr.Zero;
            try
            {
                CacheRequestPutTreeScope(req, TreeScope_Element);
                CacheRequestPutAutomationElementMode(req, AutomationElementMode_Full);
                CacheRequestAddProperty(req, UIA_BoundingRectanglePropertyId);
                CacheRequestAddProperty(req, UIA_ProcessIdPropertyId);
                CacheRequestAddProperty(req, UIA_ControlTypePropertyId);
                CacheRequestAddProperty(req, UIA_NamePropertyId);
                CacheRequestAddProperty(req, UIA_IsKeyboardFocusablePropertyId);
                CacheRequestAddProperty(req, UIA_IsEnabledPropertyId);
                CacheRequestAddProperty(req, UIA_AutomationIdPropertyId);
                CacheRequestAddProperty(req, UIA_ClassNamePropertyId);
                CacheRequestAddProperty(req, UIA_NativeWindowHandlePropertyId);
                CacheRequestAddProperty(req, UIA_IsOffscreenPropertyId);
                return req;
            }
            catch
            {
                SafeRelease(ref req);
                return IntPtr.Zero;
            }
        }

        // Slot 7: ElementFromPoint
        public static IntPtr ElementFromPoint(IntPtr uia, int screenX, int screenY)
        {
            IntPtr el = IntPtr.Zero;
            NativeMethods.POINT pt = new NativeMethods.POINT();
            pt.X = screenX;
            pt.Y = screenY;
            int hr = GetVtableDelegate<ElementFromPointDelegate>(uia, 7)(uia, pt, out el);
            return hr == 0 ? el : IntPtr.Zero;
        }

        // Slot 14: get_ControlViewWalker
        public static IntPtr GetControlViewWalker(IntPtr uia)
        {
            IntPtr walker = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(uia, 14)(uia, out walker);
            return hr == 0 ? walker : IntPtr.Zero;
        }

        // Slot 16: get_RawViewWalker
        public static IntPtr GetRawViewWalker(IntPtr uia)
        {
            IntPtr walker = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(uia, 16)(uia, out walker);
            return hr == 0 ? walker : IntPtr.Zero;
        }

        // Slot 21: CreateTrueCondition
        public static IntPtr CreateTrueCondition(IntPtr uia)
        {
            IntPtr cond = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(uia, 21)(uia, out cond);
            return hr == 0 ? cond : IntPtr.Zero;
        }

        // Slot 23: CreatePropertyCondition
        public static IntPtr CreatePropertyCondition(IntPtr uia, int propertyId, object val)
        {
            IntPtr cond = IntPtr.Zero;
            int hr = GetVtableDelegate<CreatePropertyConditionDelegate>(uia, 23)(uia, propertyId, val, out cond);
            return hr == 0 ? cond : IntPtr.Zero;
        }

        // Slot 25: CreateAndCondition
        public static IntPtr CreateAndCondition(IntPtr uia, IntPtr c1, IntPtr c2)
        {
            IntPtr cond = IntPtr.Zero;
            int hr = GetVtableDelegate<CreateBinaryConditionDelegate>(uia, 25)(uia, c1, c2, out cond);
            return hr == 0 ? cond : IntPtr.Zero;
        }

        // Slot 58: IUIAutomation2::get_AutoSetFocus
        public static int GetAutoSetFocus(IntPtr uia2)
        {
            int val = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(uia2, 58)(uia2, out val);
            return hr == 0 ? val : -1;
        }

        // Slot 59: IUIAutomation2::put_AutoSetFocus
        public static bool SetAutoSetFocus(IntPtr uia2, int val)
        {
            int hr = GetVtableDelegate<PutIntDelegate>(uia2, 59)(uia2, val);
            return hr == 0;
        }

        // --- IUIAutomationTreeWalker Helpers ---
        // Slot 3: GetParentElement
        public static IntPtr WalkerGetParent(IntPtr walker, IntPtr element)
        {
            IntPtr parent = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrInPtrOutDelegate>(walker, 3)(walker, element, out parent);
            return hr == 0 ? parent : IntPtr.Zero;
        }

        // Slot 4: GetFirstChildElement
        public static IntPtr WalkerGetFirstChild(IntPtr walker, IntPtr element)
        {
            IntPtr child = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrInPtrOutDelegate>(walker, 4)(walker, element, out child);
            return hr == 0 ? child : IntPtr.Zero;
        }

        // Slot 6: GetNextSiblingElement
        public static IntPtr WalkerGetNextSibling(IntPtr walker, IntPtr element)
        {
            IntPtr sibling = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrInPtrOutDelegate>(walker, 6)(walker, element, out sibling);
            return hr == 0 ? sibling : IntPtr.Zero;
        }

        // Slot 10: GetFirstChildElementBuildCache
        public static IntPtr WalkerGetFirstChildBuildCache(IntPtr walker, IntPtr element, IntPtr cacheReq)
        {
            if (cacheReq == IntPtr.Zero) return WalkerGetFirstChild(walker, element);
            IntPtr child = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrPtrInPtrOutDelegate>(walker, 10)(walker, element, cacheReq, out child);
            return hr == 0 ? child : IntPtr.Zero;
        }

        // Slot 12: GetNextSiblingElementBuildCache
        public static IntPtr WalkerGetNextSiblingBuildCache(IntPtr walker, IntPtr element, IntPtr cacheReq)
        {
            if (cacheReq == IntPtr.Zero) return WalkerGetNextSibling(walker, element);
            IntPtr sibling = IntPtr.Zero;
            int hr = GetVtableDelegate<PtrPtrInPtrOutDelegate>(walker, 12)(walker, element, cacheReq, out sibling);
            return hr == 0 ? sibling : IntPtr.Zero;
        }

        // --- IUIAutomationElement Helpers ---
        // Slot 3: SetFocus
        public static bool TryElementSetFocus(IntPtr element)
        {
            if (element == IntPtr.Zero) return false;
            try
            {
                int hr = GetVtableDelegate<ActionOnlyDelegate>(element, 3)(element);
                return hr == 0;
            }
            catch
            {
                return false;
            }
        }

        // Slot 6: FindAll
        public static IntPtr ElementFindAll(IntPtr element, int scope, IntPtr condition)
        {
            IntPtr arr = IntPtr.Zero;
            int hr = GetVtableDelegate<FindElementsDelegate>(element, 6)(element, scope, condition, out arr);
            return hr == 0 ? arr : IntPtr.Zero;
        }

        // Slot 10: GetCurrentPropertyValue
        public static object GetElementPropertyValue(IntPtr element, int propertyId)
        {
            if (element == IntPtr.Zero) return null;
            object val = null;
            try
            {
                int hr = GetVtableDelegate<GetCurrentPropertyValueDelegate>(element, 10)(element, propertyId, out val);
                return hr == 0 ? val : null;
            }
            catch
            {
                return null;
            }
        }

        // Slot 16: GetCurrentPattern
        public static IntPtr ElementGetPattern(IntPtr element, int patternId)
        {
            IntPtr pat = IntPtr.Zero;
            int hr = GetVtableDelegate<GetCurrentPatternDelegate>(element, 16)(element, patternId, out pat);
            return hr == 0 ? pat : IntPtr.Zero;
        }

        // Slot 20: get_CurrentProcessId
        public static int GetElementProcessId(IntPtr element)
        {
            int pid = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 20)(element, out pid);
            return hr == 0 ? pid : 0;
        }

        // Slot 21: get_CurrentControlType
        public static int GetElementControlType(IntPtr element)
        {
            int ct = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 21)(element, out ct);
            return hr == 0 ? ct : 0;
        }

        // Slot 23: get_CurrentName
        public static string GetElementName(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 23)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : "";
        }

        // Slot 27: get_CurrentIsKeyboardFocusable
        public static bool GetElementIsKeyboardFocusable(IntPtr element)
        {
            int v = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 27)(element, out v);
            return hr == 0 && v != 0;
        }

        // Slot 28: get_CurrentIsEnabled
        public static bool GetElementIsEnabled(IntPtr element)
        {
            int v = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 28)(element, out v);
            return hr == 0 && v != 0;
        }

        // Slot 29: get_CurrentAutomationId
        public static string GetElementAutomationId(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 29)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : "";
        }

        // Slot 30: get_CurrentClassName
        public static string GetElementClassName(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 30)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : "";
        }

        // Slot 31: get_CurrentHelpText
        public static string GetElementHelpText(IntPtr element)
        {
            if (element == IntPtr.Zero) return "";
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 31)(element, out bstr);
            if (hr == 0)
            {
                return ReadBstrAndFree(bstr);
            }
            object propVal = GetElementPropertyValue(element, UIA_HelpTextPropertyId);
            return propVal is string ? (string)propVal : "";
        }

        // Slot 36: get_CurrentNativeWindowHandle
        public static IntPtr GetElementNativeHwnd(IntPtr element)
        {
            IntPtr hwnd = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 36)(element, out hwnd);
            return hr == 0 ? hwnd : IntPtr.Zero;
        }

        // Slot 38: get_CurrentIsOffscreen
        public static bool GetElementIsOffscreen(IntPtr element)
        {
            int v = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 38)(element, out v);
            return hr == 0 && v != 0;
        }

        // Slot 40: get_CurrentFrameworkId
        public static string GetElementFrameworkId(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 40)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : "";
        }

        // Slot 43: get_CurrentBoundingRectangle
        public static NativeMethods.RECT GetElementBounds(IntPtr element)
        {
            NativeMethods.RECT rc = new NativeMethods.RECT();
            GetVtableDelegate<GetBoundingRectDelegate>(element, 43)(element, out rc);
            return rc;
        }

        // --- IUIAutomationElement Cached Property Helpers (with live fallback) ---
        // Slot 53: get_CachedControlType
        public static int GetCachedControlType(IntPtr element)
        {
            int ct = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 53)(element, out ct);
            return hr == 0 ? ct : GetElementControlType(element);
        }

        // Slot 55: get_CachedName
        public static string GetCachedName(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 55)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : GetElementName(element);
        }

        // Slot 59: get_CachedIsKeyboardFocusable
        public static bool GetCachedIsKeyboardFocusable(IntPtr element)
        {
            int v = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 59)(element, out v);
            return hr == 0 ? (v != 0) : GetElementIsKeyboardFocusable(element);
        }

        // Slot 60: get_CachedIsEnabled
        public static bool GetCachedIsEnabled(IntPtr element)
        {
            int v = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 60)(element, out v);
            return hr == 0 ? (v != 0) : GetElementIsEnabled(element);
        }

        // Slot 61: get_CachedAutomationId
        public static string GetCachedAutomationId(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 61)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : GetElementAutomationId(element);
        }

        // Slot 62: get_CachedClassName
        public static string GetCachedClassName(IntPtr element)
        {
            IntPtr bstr = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 62)(element, out bstr);
            return hr == 0 ? ReadBstrAndFree(bstr) : GetElementClassName(element);
        }

        // Slot 68: get_CachedNativeWindowHandle
        public static IntPtr GetCachedNativeHwnd(IntPtr element)
        {
            IntPtr hwnd = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 68)(element, out hwnd);
            return hr == 0 ? hwnd : GetElementNativeHwnd(element);
        }

        // Slot 70: get_CachedIsOffscreen
        public static bool GetCachedIsOffscreen(IntPtr element)
        {
            int v = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(element, 70)(element, out v);
            return hr == 0 ? (v != 0) : GetElementIsOffscreen(element);
        }

        // Slot 75: get_CachedBoundingRectangle
        public static NativeMethods.RECT GetCachedBounds(IntPtr element)
        {
            NativeMethods.RECT rc = new NativeMethods.RECT();
            int hr = GetVtableDelegate<GetBoundingRectDelegate>(element, 75)(element, out rc);
            return hr == 0 ? rc : GetElementBounds(element);
        }

        // Slot 44: get_CurrentLabeledBy
        public static string GetElementLabeledByName(IntPtr element)
        {
            if (element == IntPtr.Zero) return "";
            IntPtr labelEl = IntPtr.Zero;
            int hr = GetVtableDelegate<GetPtrDelegate>(element, 44)(element, out labelEl);
            if (hr == 0 && labelEl != IntPtr.Zero)
            {
                try
                {
                    return GetElementName(labelEl);
                }
                finally
                {
                    SafeRelease(ref labelEl);
                }
            }
            return "";
        }

        // --- IUIAutomationElementArray Helpers ---
        // Slot 3: get_Length, Slot 4: GetElement
        public static int GetArrayLength(IntPtr arrayPtr)
        {
            if (arrayPtr == IntPtr.Zero) return 0;
            int len = 0;
            int hr = GetVtableDelegate<GetIntDelegate>(arrayPtr, 3)(arrayPtr, out len);
            return hr == 0 ? len : 0;
        }

        public static IntPtr GetArrayElement(IntPtr arrayPtr, int index)
        {
            if (arrayPtr == IntPtr.Zero) return IntPtr.Zero;
            IntPtr el = IntPtr.Zero;
            int hr = GetVtableDelegate<GetArrayElementDelegate>(arrayPtr, 4)(arrayPtr, index, out el);
            return hr == 0 ? el : IntPtr.Zero;
        }

        // --- IUIAutomationSelectionItemPattern Slot 6: get_CurrentIsSelected ---
        public static bool SelectionItemGetIsSelected(IntPtr el)
        {
            IntPtr pat = ElementGetPattern(el, UIA_SelectionItemPatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                int val = 0;
                int hr = GetVtableDelegate<GetIntDelegate>(pat, 6)(pat, out val);
                return hr == 0 && val != 0;
            }
            finally
            {
                SafeRelease(ref pat);
            }
        }

        // --- IUIAutomationValuePattern Slot 4: get_CurrentValue ---
        public static string ValueGetCurrentValue(IntPtr el)
        {
            IntPtr pat = ElementGetPattern(el, UIA_ValuePatternId);
            if (pat == IntPtr.Zero) return null;
            try
            {
                IntPtr bstr = IntPtr.Zero;
                int hr = GetVtableDelegate<GetPtrDelegate>(pat, 4)(pat, out bstr);
                if (hr == 0 && bstr != IntPtr.Zero)
                {
                    return ReadBstrAndFree(bstr);
                }
                return null;
            }
            finally
            {
                SafeRelease(ref pat);
            }
        }

        // --- IUIAutomationValuePattern Slot 5: get_CurrentIsReadOnly ---
        public static bool ValueIsWritable(IntPtr el)
        {
            IntPtr pat = ElementGetPattern(el, UIA_ValuePatternId);
            if (pat == IntPtr.Zero) return false;
            try
            {
                int isReadOnly = 1;
                int hr = GetVtableDelegate<GetIntDelegate>(pat, 5)(pat, out isReadOnly);
                return hr == 0 && isReadOnly == 0;
            }
            finally
            {
                SafeRelease(ref pat);
            }
        }

        public static string ControlTypeIdToRole(int ct)
        {
            switch (ct)
            {
                case 50000: return "Button";
                case 50001: return "Calendar";
                case 50002: return "CheckBox";
                case 50003: return "ComboBox";
                case 50004: return "Edit";
                case 50005: return "Hyperlink";
                case 50006: return "Image";
                case 50007: return "ListItem";
                case 50008: return "List";
                case 50009: return "Menu";
                case 50010: return "MenuBar";
                case 50011: return "MenuItem";
                case 50012: return "ProgressBar";
                case 50013: return "RadioButton";
                case 50014: return "ScrollBar";
                case 50015: return "Slider";
                case 50016: return "Spinner";
                case 50017: return "StatusBar";
                case 50018: return "Tab";
                case 50019: return "TabItem";
                case 50020: return "Text";
                case 50021: return "ToolBar";
                case 50022: return "ToolTip";
                case 50023: return "Tree";
                case 50024: return "TreeItem";
                case 50025: return "Custom";
                case 50026: return "Group";
                case 50027: return "Thumb";
                case 50028: return "DataGrid";
                case 50029: return "DataItem";
                case 50030: return "Document";
                case 50031: return "SplitButton";
                case 50032: return "Window";
                case 50033: return "Pane";
                case 50034: return "Header";
                case 50035: return "HeaderItem";
                case 50036: return "Table";
                case 50037: return "TitleBar";
                case 50038: return "Separator";
                case 50039: return "SemanticZoom";
                case 50040: return "AppBar";
                default: return "Control_" + ct.ToString(CultureInfo.InvariantCulture);
            }
        }

        [Flags]
        public enum PatternMask
        {
            None           = 0,
            Invoke         = 1 << 0,
            Value          = 1 << 1,
            Toggle         = 1 << 2,
            SelectionItem  = 1 << 3,
            ExpandCollapse = 1 << 4,
            Grid           = 1 << 5,
            Table          = 1 << 6,
            Scroll         = 1 << 7,
            LegacyMSAA     = 1 << 8,
            All            = Invoke | Value | Toggle | SelectionItem | ExpandCollapse | Grid | Table | Scroll | LegacyMSAA
        }

        public static PatternMask GetAllowedPatternMask(int ct, string name)
        {
            switch (ct)
            {
                case 50000: // Button
                    return PatternMask.Invoke | PatternMask.Toggle | PatternMask.ExpandCollapse;
                case 50001: // Calendar
                    return PatternMask.Grid | PatternMask.Table;
                case 50002: // CheckBox
                    return PatternMask.Toggle;
                case 50003: // ComboBox
                    return PatternMask.Value | PatternMask.ExpandCollapse | PatternMask.LegacyMSAA;
                case 50004: // Edit
                    return PatternMask.Value | PatternMask.Scroll | PatternMask.LegacyMSAA;
                case 50005: // Hyperlink
                    return PatternMask.Invoke;
                case 50006: // Image
                    return PatternMask.None;
                case 50007: // ListItem
                    return PatternMask.Invoke | PatternMask.SelectionItem | PatternMask.LegacyMSAA;
                case 50008: // List
                    return PatternMask.Grid | PatternMask.Scroll;
                case 50009: // Menu
                case 50010: // MenuBar
                    return PatternMask.None;
                case 50011: // MenuItem
                    return PatternMask.Invoke | PatternMask.Toggle | PatternMask.SelectionItem | PatternMask.ExpandCollapse;
                case 50012: // ProgressBar
                    return PatternMask.Value;
                case 50013: // RadioButton
                    return PatternMask.Toggle | PatternMask.SelectionItem;
                case 50014: // ScrollBar
                    return PatternMask.None;
                case 50015: // Slider
                case 50016: // Spinner
                    return PatternMask.Value | PatternMask.LegacyMSAA;
                case 50017: // StatusBar
                    return PatternMask.LegacyMSAA;
                case 50018: // Tab
                    return PatternMask.None;
                case 50019: // TabItem
                    return PatternMask.SelectionItem;
                case 50020: // Text
                    return string.IsNullOrEmpty(name)
                        ? (PatternMask.Value | PatternMask.LegacyMSAA)
                        : PatternMask.Value;
                case 50021: // ToolBar
                case 50022: // ToolTip
                    return PatternMask.None;
                case 50023: // Tree
                    return PatternMask.Scroll;
                case 50024: // TreeItem
                    return PatternMask.Invoke | PatternMask.SelectionItem | PatternMask.ExpandCollapse | PatternMask.LegacyMSAA;
                case 50025: // Custom
                    return PatternMask.All;
                case 50026: // Group
                    return PatternMask.ExpandCollapse;
                case 50027: // Thumb
                    return PatternMask.None;
                case 50028: // DataGrid
                    return PatternMask.Grid | PatternMask.Table | PatternMask.Scroll;
                case 50029: // DataItem
                    return PatternMask.Value | PatternMask.SelectionItem | PatternMask.ExpandCollapse | PatternMask.LegacyMSAA;
                case 50030: // Document
                    return PatternMask.Value | PatternMask.Scroll | PatternMask.LegacyMSAA;
                case 50031: // SplitButton
                    return PatternMask.Invoke | PatternMask.Toggle | PatternMask.ExpandCollapse;
                case 50032: // Window
                case 50033: // Pane
                    return PatternMask.Scroll;
                case 50034: // Header
                    return PatternMask.None;
                case 50035: // HeaderItem
                    return PatternMask.Invoke;
                case 50036: // Table
                    return PatternMask.Grid | PatternMask.Table | PatternMask.Scroll;
                case 50037: // TitleBar
                case 50038: // Separator
                case 50039: // SemanticZoom
                case 50040: // AppBar
                    return PatternMask.None;
                default:
                    return PatternMask.All;
            }
        }
    }

    // ========================================================================
    // DPI Awareness & Interactive Desktop Isolation Scope
    // ========================================================================
    internal static class DpiHelper
    {
        private static bool _initialized = false;
        private static string _dpiModeLabel = "DPI Awareness non confermata";
        private static List<Dictionary<string, object>> _dpiDiagnostics = new List<Dictionary<string, object>>();

        public static string EnsureDpiAwareness(out List<Dictionary<string, object>> diagnostics)
        {
            if (_initialized)
            {
                diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
                return _dpiModeLabel;
            }

            if (string.Equals(Program.DpiAwarenessLevel, "per_monitor_v2", StringComparison.OrdinalIgnoreCase))
            {
                _dpiModeLabel = "per_monitor_v2";
                _dpiDiagnostics = new List<Dictionary<string, object>>();
                _initialized = true;
                diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
                return _dpiModeLabel;
            }

            List<Dictionary<string, object>> diags = new List<Dictionary<string, object>>();

            try
            {
                if (NativeMethods.SetProcessDpiAwarenessContext(NativeMethods.DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
                {
                    _dpiModeLabel = "Per-Monitor V2 (SetProcessDpiAwarenessContext(-4))";
                    _dpiDiagnostics = diags;
                    _initialized = true;
                    diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
                    return _dpiModeLabel;
                }
                int err = Marshal.GetLastWin32Error();
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["source"] = "SetProcessDpiAwarenessContext";
                d["error_code"] = err;
                d["message"] = string.Format(CultureInfo.InvariantCulture, "SetProcessDpiAwarenessContext(-4) returned false (Win32 error {0})", err);
                diags.Add(d);
            }
            catch (Exception ex)
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["source"] = "SetProcessDpiAwarenessContext";
                d["message"] = ex.Message;
                diags.Add(d);
            }

            try
            {
                int hr = NativeMethods.SetProcessDpiAwareness(NativeMethods.PROCESS_PER_MONITOR_DPI_AWARE);
                if (hr == 0)
                {
                    _dpiModeLabel = "Per-Monitor V1 (SetProcessDpiAwareness(2))";
                    _dpiDiagnostics = diags;
                    _initialized = true;
                    diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
                    return _dpiModeLabel;
                }
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["source"] = "SetProcessDpiAwareness";
                d["hresult"] = "0x" + hr.ToString("X8", CultureInfo.InvariantCulture);
                d["message"] = string.Format(CultureInfo.InvariantCulture, "SetProcessDpiAwareness(2) failed with HRESULT 0x{0:X8}", hr);
                diags.Add(d);
            }
            catch (Exception ex)
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["source"] = "SetProcessDpiAwareness";
                d["message"] = ex.Message;
                diags.Add(d);
            }

            try
            {
                if (NativeMethods.SetProcessDPIAware())
                {
                    _dpiModeLabel = "System DPI Aware (SetProcessDPIAware)";
                    _dpiDiagnostics = diags;
                    _initialized = true;
                    diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
                    return _dpiModeLabel;
                }
                int err = Marshal.GetLastWin32Error();
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["source"] = "SetProcessDPIAware";
                d["error_code"] = err;
                d["message"] = string.Format(CultureInfo.InvariantCulture, "SetProcessDPIAware() returned false (Win32 error {0})", err);
                diags.Add(d);
            }
            catch (Exception ex)
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["source"] = "SetProcessDPIAware";
                d["message"] = ex.Message;
                diags.Add(d);
            }

            _dpiModeLabel = "DPI Awareness non confermata (fallback/errore)";
            _dpiDiagnostics = diags;
            _initialized = true;
            diagnostics = new List<Dictionary<string, object>>(_dpiDiagnostics);
            return _dpiModeLabel;
        }
    }

    internal sealed class InteractiveDesktopScope : IDisposable
    {
        private readonly List<Dictionary<string, object>> _errors;
        private readonly List<Dictionary<string, object>> _diagnostics;
        private IntPtr _hDesktop = IntPtr.Zero;
        private IntPtr _origDesktop = IntPtr.Zero;
        private bool _switched = false;

        public IntPtr DesktopHandle { get { return _hDesktop; } }
        public string Note { get; private set; }

        public InteractiveDesktopScope(
            List<Dictionary<string, object>> errors,
            List<Dictionary<string, object>> diagnostics,
            bool preferInputFirst)
        {
            _errors = errors ?? new List<Dictionary<string, object>>();
            _diagnostics = diagnostics ?? new List<Dictionary<string, object>>();
            Note = "";

            _origDesktop = NativeMethods.GetThreadDesktop(NativeMethods.GetCurrentThreadId());
            string origName = NativeMethods.GetDesktopName(_origDesktop);

            if (string.Equals(origName, "default", StringComparison.OrdinalIgnoreCase))
            {
                _hDesktop = _origDesktop;
                _switched = false;
                Note = "Thread already attached to interactive desktop 'default'";
                return;
            }

            IntPtr opened = IntPtr.Zero;
            string sourceLabel = null;
            List<string> attemptNotes = new List<string>();

            if (preferInputFirst)
            {
                opened = NativeMethods.OpenInputDesktop(0, false, NativeMethods.DESKTOP_ALL_ACCESS);
                if (opened != IntPtr.Zero)
                {
                    sourceLabel = "input";
                }
                else
                {
                    attemptNotes.Add("input Win32 error " + Marshal.GetLastWin32Error().ToString(CultureInfo.InvariantCulture));
                    opened = NativeMethods.OpenDesktopW("default", 0, false, NativeMethods.DESKTOP_ALL_ACCESS);
                    if (opened != IntPtr.Zero)
                    {
                        sourceLabel = "default";
                    }
                    else
                    {
                        attemptNotes.Add("default Win32 error " + Marshal.GetLastWin32Error().ToString(CultureInfo.InvariantCulture));
                    }
                }
            }
            else
            {
                opened = NativeMethods.OpenDesktopW("default", 0, false, NativeMethods.DESKTOP_ALL_ACCESS);
                if (opened != IntPtr.Zero)
                {
                    sourceLabel = "default";
                }
                else
                {
                    attemptNotes.Add("default Win32 error " + Marshal.GetLastWin32Error().ToString(CultureInfo.InvariantCulture));
                    opened = NativeMethods.OpenInputDesktop(0, false, NativeMethods.DESKTOP_ALL_ACCESS);
                    if (opened != IntPtr.Zero)
                    {
                        sourceLabel = "input";
                    }
                    else
                    {
                        attemptNotes.Add("input Win32 error " + Marshal.GetLastWin32Error().ToString(CultureInfo.InvariantCulture));
                    }
                }
            }

            if (opened == IntPtr.Zero)
            {
                string msg = "Unable to open interactive desktop (" + string.Join("; ", attemptNotes.ToArray()) + ")";
                Dictionary<string, object> err = new Dictionary<string, object>();
                err["source"] = "InteractiveDesktop";
                err["message"] = msg;
                _errors.Add(err);
                Note = msg;
                _hDesktop = _origDesktop;
                return;
            }

            _hDesktop = opened;
            _switched = NativeMethods.SetThreadDesktop(opened);
            if (!_switched)
            {
                int errSet = Marshal.GetLastWin32Error();
                string msg = string.Format(
                    CultureInfo.InvariantCulture,
                    "SetThreadDesktop('{0}') from '{1}' returned Win32 error {2}",
                    sourceLabel,
                    origName,
                    errSet);
                Dictionary<string, object> entry = new Dictionary<string, object>();
                entry["source"] = "SetThreadDesktop";
                entry["error_code"] = errSet;
                entry["message"] = msg;
                if (errSet == 170)
                {
                    _diagnostics.Add(entry);
                }
                else
                {
                    _errors.Add(entry);
                }
                Note = msg;
                return;
            }

            Note = "Switched to interactive desktop '" + sourceLabel + "'";
        }

        public void Dispose()
        {
            if (_switched && _origDesktop != IntPtr.Zero)
            {
                if (!NativeMethods.SetThreadDesktop(_origDesktop))
                {
                    int err = Marshal.GetLastWin32Error();
                    Dictionary<string, object> diag = new Dictionary<string, object>();
                    diag["source"] = "SetThreadDesktop(restore)";
                    diag["error_code"] = err;
                    diag["message"] = string.Format(CultureInfo.InvariantCulture, "Restore original desktop failed (Win32 error {0})", err);
                    _diagnostics.Add(diag);
                }
            }
            if (_hDesktop != IntPtr.Zero && _hDesktop != _origDesktop)
            {
                if (!NativeMethods.CloseDesktop(_hDesktop))
                {
                    int err = Marshal.GetLastWin32Error();
                    Dictionary<string, object> diag = new Dictionary<string, object>();
                    diag["source"] = "CloseDesktop";
                    diag["error_code"] = err;
                    diag["message"] = string.Format(CultureInfo.InvariantCulture, "CloseDesktop failed (Win32 error {0})", err);
                    _diagnostics.Add(diag);
                }
            }
        }
    }

}
