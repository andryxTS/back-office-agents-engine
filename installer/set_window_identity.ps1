[CmdletBinding()]
param(
    [int]$TargetPid = 0,
    [string]$TitleMatch = '',
    [Parameter(Mandatory = $true)]
    [string]$AppId,
    [string]$DisplayName = '',
    [string]$IconPath = '',
    [int]$TimeoutSec = 12
)

$ErrorActionPreference = 'Stop'

$code = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class BackOfficeWindowIdentity
{
    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("shell32.dll")]
    private static extern int SHGetPropertyStoreForWindow(
        IntPtr hwnd,
        ref Guid iid,
        [Out, MarshalAs(UnmanagedType.Interface)] out IPropertyStore propertyStore);

    [DllImport("ole32.dll")]
    private static extern int PropVariantClear(ref PROPVARIANT pvar);

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private struct PROPERTYKEY
    {
        public Guid fmtid;
        public uint pid;
        public PROPERTYKEY(Guid guid, uint id)
        {
            fmtid = guid;
            pid = id;
        }
    }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    private struct PROPVARIANT
    {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr ptrVal;
        [FieldOffset(8)] public short boolVal;
    }

    private const ushort VT_BOOL = 11;
    private const ushort VT_LPWSTR = 31;

    [ComImport]
    [Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        int GetCount(out uint cProps);
        int GetAt(uint iProp, out PROPERTYKEY pkey);
        int GetValue(ref PROPERTYKEY key, out PROPVARIANT pv);
        int SetValue(ref PROPERTYKEY key, ref PROPVARIANT pv);
        int Commit();
    }

    private static readonly Guid IID_IPropertyStore = new Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99");
    private static readonly Guid AUMID_GUID = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");

    private static readonly PROPERTYKEY PKEY_RelaunchIconResource = new PROPERTYKEY(AUMID_GUID, 3);
    private static readonly PROPERTYKEY PKEY_RelaunchDisplayNameResource = new PROPERTYKEY(AUMID_GUID, 4);
    private static readonly PROPERTYKEY PKEY_AppUserModel_ID = new PROPERTYKEY(AUMID_GUID, 5);
    private static readonly PROPERTYKEY PKEY_PreventPinning = new PROPERTYKEY(AUMID_GUID, 9);

    public sealed class MatchInfo
    {
        public IntPtr Hwnd;
        public uint Pid;
        public string Title;
    }

    public static List<MatchInfo> FindWindows(int targetPid, string titleMatch)
    {
        var results = new List<MatchInfo>();
        var titleCmp = titleMatch ?? string.Empty;

        EnumWindows((hwnd, lParam) =>
        {
            if (!IsWindowVisible(hwnd)) return true;

            var clsSb = new StringBuilder(64);
            GetClassName(hwnd, clsSb, clsSb.Capacity);
            if (!string.Equals(clsSb.ToString(), "Chrome_WidgetWin_1", StringComparison.Ordinal))
            {
                return true;
            }

            var txtSb = new StringBuilder(512);
            GetWindowText(hwnd, txtSb, txtSb.Capacity);
            var title = txtSb.ToString();
            if (string.IsNullOrWhiteSpace(title)) return true;

            uint winPid;
            GetWindowThreadProcessId(hwnd, out winPid);

            bool matched = false;
            if (targetPid > 0 && winPid == (uint)targetPid)
            {
                matched = true;
            }
            if (!matched && !string.IsNullOrEmpty(titleCmp) && title.IndexOf(titleCmp, StringComparison.OrdinalIgnoreCase) >= 0)
            {
                matched = true;
            }

            if (matched)
            {
                results.Add(new MatchInfo { Hwnd = hwnd, Pid = winPid, Title = title });
            }
            return true;
        }, IntPtr.Zero);

        return results;
    }

    private static void SetStringProp(IPropertyStore store, PROPERTYKEY key, string value)
    {
        var pv = new PROPVARIANT();
        pv.vt = VT_LPWSTR;
        pv.ptrVal = Marshal.StringToCoTaskMemUni(value);
        try
        {
            int hr = store.SetValue(ref key, ref pv);
            if (hr != 0) throw Marshal.GetExceptionForHR(hr);
        }
        finally
        {
            PropVariantClear(ref pv);
        }
    }

    private static void SetBoolProp(IPropertyStore store, PROPERTYKEY key, bool value)
    {
        var pv = new PROPVARIANT();
        pv.vt = VT_BOOL;
        pv.boolVal = value ? (short)-1 : (short)0;
        try
        {
            int hr = store.SetValue(ref key, ref pv);
            if (hr != 0) throw Marshal.GetExceptionForHR(hr);
        }
        finally
        {
            PropVariantClear(ref pv);
        }
    }

    public static void Apply(IntPtr hwnd, string appId, string displayName, string iconResource)
    {
        Guid iid = IID_IPropertyStore;
        IPropertyStore store;
        int hr = SHGetPropertyStoreForWindow(hwnd, ref iid, out store);
        if (hr != 0 || store == null)
        {
            throw new COMException("SHGetPropertyStoreForWindow failed", hr);
        }
        try
        {
            SetStringProp(store, PKEY_AppUserModel_ID, appId);
            if (!string.IsNullOrWhiteSpace(displayName))
            {
                SetStringProp(store, PKEY_RelaunchDisplayNameResource, displayName);
            }
            if (!string.IsNullOrWhiteSpace(iconResource))
            {
                SetStringProp(store, PKEY_RelaunchIconResource, iconResource);
            }
            SetBoolProp(store, PKEY_PreventPinning, true);

            int commitHr = store.Commit();
            if (commitHr != 0) throw Marshal.GetExceptionForHR(commitHr);
        }
        finally
        {
            Marshal.ReleaseComObject(store);
        }
    }
}
'@

Add-Type -TypeDefinition $code -Language CSharp

$iconResource = ''
if (-not [string]::IsNullOrWhiteSpace($IconPath) -and (Test-Path -LiteralPath $IconPath -PathType Leaf)) {
    $resolvedIcon = (Resolve-Path -LiteralPath $IconPath).Path
    $iconResource = "$resolvedIcon,0"
}

$deadline = (Get-Date).AddSeconds([Math]::Max(1, $TimeoutSec))
$appliedOnce = $false

while ((Get-Date) -lt $deadline) {
    $matches = [BackOfficeWindowIdentity]::FindWindows($TargetPid, $TitleMatch)
    if ($matches.Count -gt 0) {
        foreach ($m in $matches) {
            [BackOfficeWindowIdentity]::Apply($m.Hwnd, $AppId, $DisplayName, $iconResource)
            Write-Output ("WINDOW_IDENTITY_APPLIED hwnd={0} pid={1} appId={2} title={3}" -f $m.Hwnd, $m.Pid, $AppId, $m.Title)
        }
        if ($appliedOnce) {
            break
        }
        $appliedOnce = $true
        Start-Sleep -Milliseconds 1500
        continue
    }
    Start-Sleep -Milliseconds 300
}

if (-not $appliedOnce) {
    Write-Output ("WINDOW_IDENTITY_NOT_FOUND targetPid={0} titleMatch={1} appId={2}" -f $TargetPid, $TitleMatch, $AppId)
}

exit 0
