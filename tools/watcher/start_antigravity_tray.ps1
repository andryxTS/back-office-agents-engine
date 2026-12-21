<#
.SYNOPSIS
    Avvia Antigravity 2.0 al login Windows nascondendolo automaticamente nella Tray Icon nativa.
.DESCRIPTION
    Idempotente e senza finestre console (lanciato via launch_antigravity_tray_hidden.pyw):
    1. Se Antigravity è già attivo, esce senza interferire.
    2. Attende un breve delay di stabilizzazione al login ($StartupDelaySec).
    3. Avvia Antigravity.exe minimizzato.
    4. Attende la finestra principale e l'inizializzazione dei sidecar ($PostWindowSettleSec).
    5. Se `runInBackground` è abilitato in %APPDATA%\Antigravity\app_storage.json,
       invia WM_CLOSE alla finestra così Antigravity resta operativo nella Tray Icon.
       In caso contrario lascia la finestra minimizzata senza chiuderla.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [int]$StartupDelaySec = 10,
    [int]$WaitWindowTimeoutSec = 90,
    [int]$PostWindowSettleSec = 4
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

function Write-TrayLog {
    param([string]$Message)
    try {
        $logPath = Join-Path $env:TEMP 'antigravity_tray_autostart.log'
        if (Test-Path -LiteralPath $logPath -PathType Leaf) {
            $info = Get-Item -LiteralPath $logPath -ErrorAction SilentlyContinue
            if ($null -ne $info -and $info.Length -gt 65536) {
                Remove-Item -LiteralPath $logPath -Force -ErrorAction SilentlyContinue
            }
        }
        $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        Add-Content -LiteralPath $logPath -Value "[$ts] $Message" -Encoding UTF8
    } catch {
    }
}

function Resolve-AntigravityExe {
    $candidates = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'))
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
        $candidates.Add((Join-Path $env:ProgramFiles 'Antigravity\Antigravity.exe'))
    }
    foreach ($cand in $candidates) {
        if (Test-Path -LiteralPath $cand -PathType Leaf) {
            return $cand
        }
    }
    return $candidates[0]
}

function Test-AntigravityRunInBackground {
    if ([string]::IsNullOrWhiteSpace($env:APPDATA)) {
        return $false
    }
    $storagePath = Join-Path $env:APPDATA 'Antigravity\app_storage.json'
    if (-not (Test-Path -LiteralPath $storagePath -PathType Leaf)) {
        return $false
    }
    try {
        $raw = Get-Content -LiteralPath $storagePath -Raw -Encoding UTF8
        $obj = $raw | ConvertFrom-Json
        if ($null -eq $obj) {
            return $false
        }
        $prop = $obj.PSObject.Properties['runInBackground']
        if ($null -eq $prop -or $null -eq $prop.Value) {
            return $false
        }
        if ($prop.Value -is [bool]) {
            return [bool]$prop.Value
        }
        return ([string]$prop.Value).Trim().ToLowerInvariant() -eq 'true'
    } catch {
        return $false
    }
}

function Ensure-Win32Helper {
    if (-not ([System.Management.Automation.PSTypeName]'AntigravityTrayWin32').Type) {
        Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class AntigravityTrayWin32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool IsWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowTextLength(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);

    public const int SW_SHOWMINNOACTIVE = 7;
    public const uint WM_CLOSE = 0x0010;

    public static IntPtr FindMainWindow(int[] targetPids) {
        HashSet<uint> pidSet = new HashSet<uint>();
        if (targetPids != null) {
            foreach (int p in targetPids) {
                if (p > 0) pidSet.Add((uint)p);
            }
        }
        if (pidSet.Count == 0) return IntPtr.Zero;

        IntPtr found = IntPtr.Zero;
        EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
            if (!IsWindowVisible(hWnd)) return true;
            uint winPid = 0;
            GetWindowThreadProcessId(hWnd, out winPid);
            if (!pidSet.Contains(winPid)) return true;
            StringBuilder cls = new StringBuilder(128);
            GetClassName(hWnd, cls, cls.Capacity);
            if (!string.Equals(cls.ToString(), "Chrome_WidgetWin_1", StringComparison.OrdinalIgnoreCase)) {
                return true;
            }
            if (GetWindowTextLength(hWnd) <= 0) return true;
            found = hWnd;
            return false;
        }, IntPtr.Zero);
        return found;
    }
}
'@
    }
}

$exePath = Resolve-AntigravityExe
$exeExists = (-not [string]::IsNullOrWhiteSpace($exePath)) -and (Test-Path -LiteralPath $exePath -PathType Leaf)
$runningProcs = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue)
$alreadyRunning = $runningProcs.Count -gt 0
$runInBackground = Test-AntigravityRunInBackground

if ($DryRun) {
    $action = if ($alreadyRunning) {
        'skip_already_running'
    } elseif ($runInBackground) {
        'launch_and_close_to_tray'
    } else {
        'launch_minimized_fallback'
    }
    [PSCustomObject]@{
        ok                = $exeExists
        exe_path          = $exePath
        exe_exists        = $exeExists
        already_running   = $alreadyRunning
        run_in_background = $runInBackground
        action_on_logon   = $action
    } | ConvertTo-Json -Depth 3
    if ($exeExists) { exit 0 } else { exit 1 }
}

if ($alreadyRunning) {
    Write-TrayLog "Antigravity già in esecuzione (processi=$($runningProcs.Count)): nessuna azione."
    exit 0
}

if ($StartupDelaySec -gt 0) {
    Start-Sleep -Seconds $StartupDelaySec
}

$runningAfterDelay = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue)
if ($runningAfterDelay.Count -gt 0) {
    Write-TrayLog "Antigravity avviato dall'utente durante attesa ($($runningAfterDelay.Count) processi): uscita."
    exit 0
}

if (-not $exeExists) {
    Write-TrayLog "ERRORE: Antigravity.exe non trovato in '$exePath'."
    exit 1
}

Ensure-Win32Helper
Write-TrayLog "Avvio minimizzato: $exePath (run_in_background=$runInBackground)"
$null = Start-Process -FilePath $exePath -WindowStyle Minimized

$deadline = (Get-Date).AddSeconds([Math]::Max(5, $WaitWindowTimeoutSec))
$mainHwnd = [IntPtr]::Zero
while ((Get-Date) -lt $deadline) {
    $pidsNow = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue | ForEach-Object { [int]$_.Id })
    if ($pidsNow.Count -gt 0) {
        $mainHwnd = [AntigravityTrayWin32]::FindMainWindow($pidsNow)
        if ($mainHwnd -ne [IntPtr]::Zero) {
            break
        }
    }
    Start-Sleep -Milliseconds 500
}

if ($mainHwnd -eq [IntPtr]::Zero) {
    Write-TrayLog "Timeout ($WaitWindowTimeoutSec s) in attesa della finestra principale Antigravity."
    exit 0
}

[void][AntigravityTrayWin32]::ShowWindow($mainHwnd, [AntigravityTrayWin32]::SW_SHOWMINNOACTIVE)

if ($PostWindowSettleSec -gt 0) {
    Start-Sleep -Seconds $PostWindowSettleSec
}

$runInBgNow = Test-AntigravityRunInBackground
if (-not $runInBgNow) {
    Write-TrayLog "AVVISO: Settings -> Preferences -> General -> Run in background non è attivo; finestra lasciata minimizzata."
    exit 0
}

$pidsFinal = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue | ForEach-Object { [int]$_.Id })
$hwndFinal = if ($pidsFinal.Count -gt 0) { [AntigravityTrayWin32]::FindMainWindow($pidsFinal) } else { [IntPtr]::Zero }
if ($hwndFinal -eq [IntPtr]::Zero -and [AntigravityTrayWin32]::IsWindow($mainHwnd)) {
    $hwndFinal = $mainHwnd
}

if ($hwndFinal -ne [IntPtr]::Zero) {
    [void][AntigravityTrayWin32]::PostMessage($hwndFinal, [AntigravityTrayWin32]::WM_CLOSE, [IntPtr]::Zero, [IntPtr]::Zero)
    Write-TrayLog "WM_CLOSE inviato con successo: Antigravity ridotto alla Tray Icon nativa."
} else {
    Write-TrayLog "Finestra principale non più visibile (già ridotta a tray)."
}

exit 0
