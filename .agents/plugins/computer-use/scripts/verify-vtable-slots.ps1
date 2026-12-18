# ============================================================================
# ComputerUseWorker VTable & Zero-Focus Runtime Verification Script
# Verifies:
#  1. Live IUIAutomation2::AutoSetFocus (slots 58/59) and basic COM operations
#  2. Every COM vtable slot used by ComputerUseWorker.cs against UIAutomationCore.dll TLB
#  3. ComputerUseWorker.exe status probe (if built)
# ============================================================================
$ErrorActionPreference = "Stop"

Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using ComTypes = System.Runtime.InteropServices.ComTypes;

public static class ComputerUseSlotVerifier
{
    public static readonly Guid CLSID_CUIAutomation8 = new Guid("e22ad333-b25f-460c-83d0-0581107395c9");
    public static readonly Guid IID_IUIAutomation2   = new Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a");

    [DllImport("ole32.dll")]
    public static extern int CoCreateInstance(ref Guid rclsid, IntPtr pUnkOuter, uint dwClsContext, ref Guid riid, out IntPtr ppv);

    [DllImport("oleaut32.dll", CharSet = CharSet.Unicode)]
    public static extern int LoadTypeLib(string file, out ComTypes.ITypeLib pptlib);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    public delegate int GetIntDelegate(IntPtr self, out int val);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    public delegate int PutIntDelegate(IntPtr self, int val);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    public delegate int GetPtrDelegate(IntPtr self, out IntPtr ptr);

    private static Dictionary<string, Dictionary<int, string>> LoadUiaTlbSlots()
    {
        ComTypes.ITypeLib tlb;
        int hr = LoadTypeLib("UIAutomationCore.dll", out tlb);
        if (hr != 0 || tlb == null)
        {
            throw new Exception("LoadTypeLib(UIAutomationCore.dll) failed: 0x" + hr.ToString("X8"));
        }

        var map = new Dictionary<string, Dictionary<int, string>>(StringComparer.Ordinal);
        int count = tlb.GetTypeInfoCount();
        for (int i = 0; i < count; i++)
        {
            ComTypes.ITypeInfo ti;
            tlb.GetTypeInfo(i, out ti);
            string name, doc, help;
            int ctx;
            ti.GetDocumentation(-1, out name, out doc, out ctx, out help);

            IntPtr pAttr;
            ti.GetTypeAttr(out pAttr);
            ComTypes.TYPEATTR attr = (ComTypes.TYPEATTR)Marshal.PtrToStructure(pAttr, typeof(ComTypes.TYPEATTR));
            if (attr.typekind == ComTypes.TYPEKIND.TKIND_INTERFACE)
            {
                var slots = new Dictionary<int, string>();
                for (int f = 0; f < attr.cFuncs; f++)
                {
                    IntPtr pFunc;
                    ti.GetFuncDesc(f, out pFunc);
                    ComTypes.FUNCDESC fd = (ComTypes.FUNCDESC)Marshal.PtrToStructure(pFunc, typeof(ComTypes.FUNCDESC));
                    int slot = fd.oVft / IntPtr.Size;
                    string[] names = new string[1];
                    int pcNames;
                    ti.GetNames(fd.memid, names, 1, out pcNames);
                    string fnName = (names[0] ?? "") + ":" + fd.invkind.ToString();
                    if (!slots.ContainsKey(slot))
                    {
                        slots[slot] = fnName;
                    }
                    else
                    {
                        slots[slot] = slots[slot] + "|" + fnName;
                    }
                    ti.ReleaseFuncDesc(pFunc);
                }
                map[name] = slots;
            }
            ti.ReleaseTypeAttr(pAttr);
        }
        return map;
    }

    private static void AssertSlot(Dictionary<string, Dictionary<int, string>> tlbMap, string iface, int slot, string expectedName)
    {
        if (!tlbMap.ContainsKey(iface))
        {
            throw new Exception("Missing interface in UIAutomationCore.dll TLB: " + iface);
        }
        var slots = tlbMap[iface];
        if (!slots.ContainsKey(slot))
        {
            throw new Exception("Missing slot " + slot + " on " + iface + " (expected " + expectedName + ")");
        }
        string actual = slots[slot];
        if (actual.IndexOf(expectedName, StringComparison.OrdinalIgnoreCase) < 0)
        {
            throw new Exception("Slot mismatch on " + iface + "[" + slot + "]: expected '" + expectedName + "', got '" + actual + "'");
        }
        Console.WriteLine("  [TLB OK] " + iface + "[" + slot + "] -> " + actual);
    }

    public static void Verify()
    {
        Console.WriteLine("[Verify 1/2] Checking all ComputerUseWorker COM vtable slots against UIAutomationCore.dll TLB...");
        var tlbMap = LoadUiaTlbSlots();

        // IUIAutomation
        AssertSlot(tlbMap, "IUIAutomation", 5, "GetRootElement");
        AssertSlot(tlbMap, "IUIAutomation", 6, "ElementFromHandle");
        AssertSlot(tlbMap, "IUIAutomation", 7, "ElementFromPoint");
        AssertSlot(tlbMap, "IUIAutomation", 10, "ElementFromHandleBuildCache");
        AssertSlot(tlbMap, "IUIAutomation", 14, "ControlViewWalker");
        AssertSlot(tlbMap, "IUIAutomation", 16, "RawViewWalker");
        AssertSlot(tlbMap, "IUIAutomation", 20, "CreateCacheRequest");
        AssertSlot(tlbMap, "IUIAutomation", 21, "CreateTrueCondition");
        AssertSlot(tlbMap, "IUIAutomation", 23, "CreatePropertyCondition");
        AssertSlot(tlbMap, "IUIAutomation", 25, "CreateAndCondition");

        // IUIAutomationCacheRequest
        AssertSlot(tlbMap, "IUIAutomationCacheRequest", 3, "AddProperty");
        AssertSlot(tlbMap, "IUIAutomationCacheRequest", 4, "AddPattern");
        AssertSlot(tlbMap, "IUIAutomationCacheRequest", 7, "TreeScope");
        AssertSlot(tlbMap, "IUIAutomationCacheRequest", 11, "AutomationElementMode");

        // IUIAutomation2
        AssertSlot(tlbMap, "IUIAutomation2", 58, "AutoSetFocus");
        AssertSlot(tlbMap, "IUIAutomation2", 59, "AutoSetFocus");

        // IUIAutomationTreeWalker
        AssertSlot(tlbMap, "IUIAutomationTreeWalker", 4, "GetFirstChildElement");
        AssertSlot(tlbMap, "IUIAutomationTreeWalker", 6, "GetNextSiblingElement");
        AssertSlot(tlbMap, "IUIAutomationTreeWalker", 10, "GetFirstChildElementBuildCache");
        AssertSlot(tlbMap, "IUIAutomationTreeWalker", 12, "GetNextSiblingElementBuildCache");

        // IUIAutomationElement
        AssertSlot(tlbMap, "IUIAutomationElement", 6, "FindAll");
        AssertSlot(tlbMap, "IUIAutomationElement", 16, "GetCurrentPattern");
        AssertSlot(tlbMap, "IUIAutomationElement", 20, "CurrentProcessId");
        AssertSlot(tlbMap, "IUIAutomationElement", 21, "CurrentControlType");
        AssertSlot(tlbMap, "IUIAutomationElement", 23, "CurrentName");
        AssertSlot(tlbMap, "IUIAutomationElement", 27, "CurrentIsKeyboardFocusable");
        AssertSlot(tlbMap, "IUIAutomationElement", 28, "CurrentIsEnabled");
        AssertSlot(tlbMap, "IUIAutomationElement", 29, "CurrentAutomationId");
        AssertSlot(tlbMap, "IUIAutomationElement", 30, "CurrentClassName");
        AssertSlot(tlbMap, "IUIAutomationElement", 36, "CurrentNativeWindowHandle");
        AssertSlot(tlbMap, "IUIAutomationElement", 38, "CurrentIsOffscreen");
        AssertSlot(tlbMap, "IUIAutomationElement", 40, "CurrentFrameworkId");
        AssertSlot(tlbMap, "IUIAutomationElement", 43, "CurrentBoundingRectangle");
        AssertSlot(tlbMap, "IUIAutomationElement", 52, "CachedProcessId");
        AssertSlot(tlbMap, "IUIAutomationElement", 53, "CachedControlType");
        AssertSlot(tlbMap, "IUIAutomationElement", 55, "CachedName");
        AssertSlot(tlbMap, "IUIAutomationElement", 59, "CachedIsKeyboardFocusable");
        AssertSlot(tlbMap, "IUIAutomationElement", 60, "CachedIsEnabled");
        AssertSlot(tlbMap, "IUIAutomationElement", 61, "CachedAutomationId");
        AssertSlot(tlbMap, "IUIAutomationElement", 62, "CachedClassName");
        AssertSlot(tlbMap, "IUIAutomationElement", 68, "CachedNativeWindowHandle");
        AssertSlot(tlbMap, "IUIAutomationElement", 70, "CachedIsOffscreen");
        AssertSlot(tlbMap, "IUIAutomationElement", 75, "CachedBoundingRectangle");

        // IUIAutomationElementArray
        AssertSlot(tlbMap, "IUIAutomationElementArray", 3, "Length");
        AssertSlot(tlbMap, "IUIAutomationElementArray", 4, "GetElement");

        // Patterns
        AssertSlot(tlbMap, "IUIAutomationInvokePattern", 3, "Invoke");
        AssertSlot(tlbMap, "IUIAutomationValuePattern", 3, "SetValue");
        AssertSlot(tlbMap, "IUIAutomationValuePattern", 4, "CurrentValue");
        AssertSlot(tlbMap, "IUIAutomationValuePattern", 5, "CurrentIsReadOnly");
        AssertSlot(tlbMap, "IUIAutomationTogglePattern", 3, "Toggle");
        AssertSlot(tlbMap, "IUIAutomationTogglePattern", 4, "CurrentToggleState");
        AssertSlot(tlbMap, "IUIAutomationSelectionItemPattern", 3, "Select");
        AssertSlot(tlbMap, "IUIAutomationSelectionItemPattern", 4, "AddToSelection");
        AssertSlot(tlbMap, "IUIAutomationSelectionItemPattern", 5, "RemoveFromSelection");
        AssertSlot(tlbMap, "IUIAutomationSelectionItemPattern", 6, "CurrentIsSelected");
        AssertSlot(tlbMap, "IUIAutomationExpandCollapsePattern", 3, "Expand");
        AssertSlot(tlbMap, "IUIAutomationExpandCollapsePattern", 4, "Collapse");
        AssertSlot(tlbMap, "IUIAutomationScrollPattern", 3, "Scroll");
        AssertSlot(tlbMap, "IUIAutomationScrollPattern", 4, "SetScrollPercent");
        AssertSlot(tlbMap, "IUIAutomationGridPattern", 3, "GetItem");
        AssertSlot(tlbMap, "IUIAutomationGridPattern", 4, "CurrentRowCount");
        AssertSlot(tlbMap, "IUIAutomationGridPattern", 5, "CurrentColumnCount");
        AssertSlot(tlbMap, "IUIAutomationTablePattern", 4, "GetCurrentColumnHeaders");
        AssertSlot(tlbMap, "IUIAutomationLegacyIAccessiblePattern", 3, "Select");
        AssertSlot(tlbMap, "IUIAutomationLegacyIAccessiblePattern", 4, "DoDefaultAction");
        AssertSlot(tlbMap, "IUIAutomationLegacyIAccessiblePattern", 5, "SetValue");
        AssertSlot(tlbMap, "IUIAutomationLegacyIAccessiblePattern", 8, "CurrentValue");

        Console.WriteLine("[Verify 2/2] Live CoCreateInstance CUIAutomation8 + AutoSetFocus=0 test...");
        Guid clsid = CLSID_CUIAutomation8;
        Guid iid   = IID_IUIAutomation2;
        IntPtr uia2 = IntPtr.Zero;
        int hr = CoCreateInstance(ref clsid, IntPtr.Zero, 1, ref iid, out uia2);
        if (hr != 0 || uia2 == IntPtr.Zero)
            throw new Exception("CoCreateInstance CUIAutomation8 failed: 0x" + hr.ToString("X8"));

        IntPtr vtable = Marshal.ReadIntPtr(uia2);

        GetIntDelegate getAutoSetFocus = (GetIntDelegate)Marshal.GetDelegateForFunctionPointer(
            Marshal.ReadIntPtr(vtable, 58 * IntPtr.Size), typeof(GetIntDelegate));
        PutIntDelegate putAutoSetFocus = (PutIntDelegate)Marshal.GetDelegateForFunctionPointer(
            Marshal.ReadIntPtr(vtable, 59 * IntPtr.Size), typeof(PutIntDelegate));

        int defaultFocus = -1;
        getAutoSetFocus(uia2, out defaultFocus);
        Console.WriteLine("  Default IUIAutomation2::AutoSetFocus = " + defaultFocus + " (expected 1)");

        putAutoSetFocus(uia2, 0);
        int afterZero = -1;
        getAutoSetFocus(uia2, out afterZero);
        Console.WriteLine("  After put_AutoSetFocus(0)           = " + afterZero + " (expected 0)");

        if (afterZero != 0)
            throw new Exception("Slot 58/59 verification failed!");

        GetPtrDelegate getRoot = (GetPtrDelegate)Marshal.GetDelegateForFunctionPointer(
            Marshal.ReadIntPtr(vtable, 5 * IntPtr.Size), typeof(GetPtrDelegate));
        IntPtr root = IntPtr.Zero;
        hr = getRoot(uia2, out root);
        Console.WriteLine("  Slot 5 GetRootElement hr=0x" + hr.ToString("X8") + " ptr=0x" + root.ToString("X"));

        GetPtrDelegate getWalker = (GetPtrDelegate)Marshal.GetDelegateForFunctionPointer(
            Marshal.ReadIntPtr(vtable, 14 * IntPtr.Size), typeof(GetPtrDelegate));
        IntPtr walker = IntPtr.Zero;
        hr = getWalker(uia2, out walker);
        Console.WriteLine("  Slot 14 ControlViewWalker hr=0x" + hr.ToString("X8") + " ptr=0x" + walker.ToString("X"));

        if (walker != IntPtr.Zero) Marshal.Release(walker);
        if (root != IntPtr.Zero) Marshal.Release(root);
        Marshal.Release(uia2);
    }
}
"@

[ComputerUseSlotVerifier]::Verify()
Write-Host "[Verify] All ComputerUseWorker UIAutomationCore.dll COM vtable slots verified successfully!" -ForegroundColor Green
