<#
.SYNOPSIS
    Invia uno o piu file selezionati (es. da Windows "Invia a") al Sidecar Back-Office :3016.
.DESCRIPTION
    Risolve il percorso completo del file target (priorita al primo file valido passato),
    verifica che il sidecar http://127.0.0.1:3016 sia attivo (avviando silenziosamente
    il task pianificato "AntigravityWordServer" se necessario, max 4s di attesa) e invia
    POST /api/navigate con payload JSON codificato rigorosamente in UTF-8.
    Se clients == 0, registra l'evento nel log senza aprire browser esterni indesiderati,
    salvo passaggio esplicito di -OpenBrowserIfNoClient / --open-browser-if-no-client.
    Porta in primo piano la finestra Antigravity esistente tramite API Win32 (Focus-AntigravityWindow)
    senza invocare antigravity:// o aprire nuove chat (disattivabile con -NoFocus / --no-focus).
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [switch]$OpenBrowserIfNoClient,
    [switch]$NoFocus,
    [switch]$SkipAhuia,
    [string[]]$FilePath,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Files
)

$ErrorActionPreference = 'Stop'

# Forza UTF-8 su console/stream PowerShell (Windows PowerShell 5.1 e PS 7+)
try {
    [Console]::InputEncoding  = [System.Text.Encoding]::UTF8
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # In esecuzione -WindowStyle Hidden senza console collegata puo sollevare Handle non valido: ignorabile.
}

$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$LogPath   = Join-Path $ScriptDir 'send_to_sidecar.log'
$BaseUrl   = 'http://127.0.0.1:3016'

function Write-SidecarLog {
    param(
        [string]$Level,
        [string]$Message
    )
    $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff')
    $line = "[$ts] [$Level] $Message"
    try {
        if ((Test-Path -LiteralPath $LogPath) -and ((Get-Item -LiteralPath $LogPath).Length -gt 262144)) {
            $tail = Get-Content -LiteralPath $LogPath -Tail 200 -Encoding UTF8 -ErrorAction SilentlyContinue
            [System.IO.File]::WriteAllLines($LogPath, @($tail), (New-Object System.Text.UTF8Encoding($false)))
        }
        [System.IO.File]::AppendAllText($LogPath, $line + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))
    } catch {
        try {
            $fallbackLog = Join-Path $env:TEMP 'antigravity_send_to_sidecar.log'
            [System.IO.File]::AppendAllText($fallbackLog, $line + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))
        } catch {
            # Non bloccare mai l'esecuzione per un errore di logging
        }
    }
}

function Test-SidecarAlive {
    param([int]$TimeoutSec = 1)
    try {
        $null = Invoke-RestMethod -Method Get -Uri "$BaseUrl/api/list-docs" -TimeoutSec $TimeoutSec
        return $true
    } catch {
        return $false
    }
}

function Start-SidecarSilently {
    $taskStarted = $false
    try {
        $null = & schtasks.exe /query /tn "AntigravityWordServer" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $null = & schtasks.exe /run /tn "AntigravityWordServer" 2>$null
            if ($LASTEXITCODE -eq 0) {
                $taskStarted = $true
                Write-SidecarLog -Level 'INFO' -Message 'Avviato task pianificato AntigravityWordServer.'
            }
        }
    } catch {
        Write-SidecarLog -Level 'WARN' -Message "Errore interrogazione/avvio schtasks: $($_.Exception.Message)"
    }

    if (-not $taskStarted) {
        $pywPath = Join-Path $ScriptDir 'launch_hidden.pyw'
        $cmdPath = Join-Path $ScriptDir 'launch_server.cmd'
        $pyRunner = $null
        foreach ($name in @('pythonw.exe', 'python.exe')) {
            $cmds = @(Get-Command -Name $name -All -ErrorAction SilentlyContinue)
            foreach ($c in $cmds) {
                if ($null -ne $c -and $null -ne $c.PSObject.Properties['Source']) {
                    $src = [string]$c.Source
                    if ((Test-Path -LiteralPath $src -PathType Leaf) -and ($src -notmatch 'WindowsApps')) {
                        $pyRunner = $src
                        break
                    }
                }
            }
            if ($pyRunner) { break }
        }
        if (-not $pyRunner) {
            foreach ($ver in @('Python312', 'Python313', 'Python311', 'Python310')) {
                foreach ($cand in @(
                    (Join-Path $env:LOCALAPPDATA "Programs\Python\$ver\pythonw.exe"),
                    (Join-Path $env:ProgramFiles "$ver\pythonw.exe"),
                    (Join-Path $env:LOCALAPPDATA "Programs\Python\$ver\python.exe"),
                    (Join-Path $env:ProgramFiles "$ver\python.exe")
                )) {
                    if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf) -and ($cand -notmatch 'WindowsApps')) {
                        $pyRunner = $cand
                        break
                    }
                }
                if ($pyRunner) { break }
            }
        }
        if ($pyRunner -and (Test-Path -LiteralPath $pywPath -PathType Leaf)) {
            $psiPy = New-Object System.Diagnostics.ProcessStartInfo
            $psiPy.FileName = $pyRunner
            $psiPy.Arguments = "`"$pywPath`""
            $psiPy.WorkingDirectory = $ScriptDir
            $psiPy.UseShellExecute = $false
            $psiPy.CreateNoWindow = $true
            [void][System.Diagnostics.Process]::Start($psiPy)
            Write-SidecarLog -Level 'INFO' -Message "Avvio fallback background via launch_hidden.pyw ($pyRunner)."
        } elseif (Test-Path -LiteralPath $cmdPath -PathType Leaf) {
            $psiCmd = New-Object System.Diagnostics.ProcessStartInfo
            $psiCmd.FileName = 'cmd.exe'
            $psiCmd.Arguments = "/c `"$cmdPath`""
            $psiCmd.WorkingDirectory = $ScriptDir
            $psiCmd.UseShellExecute = $false
            $psiCmd.CreateNoWindow = $true
            [void][System.Diagnostics.Process]::Start($psiCmd)
            Write-SidecarLog -Level 'INFO' -Message "Avvio fallback background via launch_server.cmd."
        } else {
            Write-SidecarLog -Level 'ERROR' -Message 'Nessun launcher fallback trovato (launch_hidden.pyw / launch_server.cmd).'
            return $false
        }
    }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt 4000) {
        Start-Sleep -Milliseconds 250
        if (Test-SidecarAlive -TimeoutSec 1) {
            Write-SidecarLog -Level 'INFO' -Message "Sidecar :3016 attivo dopo $($sw.ElapsedMilliseconds) ms."
            return $true
        }
    }
    return $false
}

function Initialize-AntigravityWin32Type {
    if (-not ([System.Management.Automation.PSTypeName]'AntigravityWin32Focus').Type) {
        Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class AntigravityWin32Focus {
    public const int SW_RESTORE = 9;
    public const int ASFW_ANY = -1;
    public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
    public static readonly IntPtr HWND_NOTOPMOST = new IntPtr(-2);
    public const uint SWP_NOSIZE = 0x0001;
    public const uint SWP_NOMOVE = 0x0002;
    public const uint SWP_SHOWWINDOW = 0x0040;
    public const byte VK_MENU = 0x12;
    public const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
    public const uint KEYEVENTF_KEYUP = 0x0002;
    public const uint WM_COPYDATA = 0x004A;

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct COPYDATASTRUCT {
        public IntPtr dwData;
        public uint cbData;
        public IntPtr lpData;
    }

    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowTextLength(IntPtr hWnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, [MarshalAs(UnmanagedType.Bool)] bool fAttach);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool BringWindowToTop(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool AllowSetForegroundWindow(int dwProcessId);

    [DllImport("user32.dll")]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    [DllImport("user32.dll", EntryPoint = "FindWindowW", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);

    [DllImport("user32.dll", EntryPoint = "SendMessageW", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr SendMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, ref COPYDATASTRUCT lParam);

    public static bool TrySendCopyData(IntPtr hWnd, string payload, out IntPtr sendResult, out int lastError) {
        sendResult = IntPtr.Zero;
        lastError = 0;
        if (hWnd == IntPtr.Zero || payload == null) {
            return false;
        }

        IntPtr lpData = IntPtr.Zero;
        try {
            lpData = Marshal.StringToHGlobalUni(payload);
            COPYDATASTRUCT cds = new COPYDATASTRUCT();
            cds.dwData = IntPtr.Zero;
            cds.cbData = (uint)((payload.Length + 1) * 2);
            cds.lpData = lpData;

            sendResult = SendMessageW(hWnd, WM_COPYDATA, IntPtr.Zero, ref cds);
            lastError = Marshal.GetLastWin32Error();
            return sendResult != IntPtr.Zero;
        } finally {
            if (lpData != IntPtr.Zero) {
                Marshal.FreeHGlobal(lpData);
            }
        }
    }

    public static IntPtr FindBestAntigravityWindow(uint[] pids, out uint foundPid, out string foundClass, out int foundTitleLen) {
        foundPid = 0;
        foundClass = string.Empty;
        foundTitleLen = 0;

        if (pids == null || pids.Length == 0) {
            return IntPtr.Zero;
        }

        HashSet<uint> pidSet = new HashSet<uint>(pids);
        IntPtr bestHwnd = IntPtr.Zero;
        uint bestPid = 0;
        string bestClass = string.Empty;
        int bestTitleLen = 0;
        int bestScore = -1;

        EnumWindows((hWnd, lParam) => {
            if (!IsWindowVisible(hWnd)) {
                return true;
            }

            uint winPid = 0;
            GetWindowThreadProcessId(hWnd, out winPid);
            if (!pidSet.Contains(winPid)) {
                return true;
            }

            RECT rect;
            if (!GetWindowRect(hWnd, out rect)) {
                return true;
            }

            int width = rect.Right - rect.Left;
            int height = rect.Bottom - rect.Top;
            if ((width <= 0 || height <= 0) && !IsIconic(hWnd)) {
                return true;
            }

            StringBuilder classSb = new StringBuilder(256);
            GetClassName(hWnd, classSb, classSb.Capacity);
            string cls = classSb.ToString();
            int titleLen = GetWindowTextLength(hWnd);

            int score = 0;
            if (string.Equals(cls, "Chrome_WidgetWin_1", StringComparison.OrdinalIgnoreCase)) {
                score += 1000;
            }
            if (titleLen > 0) {
                score += 100;
            }
            if (!IsIconic(hWnd)) {
                score += 10;
            }

            if (score > bestScore) {
                bestScore = score;
                bestHwnd = hWnd;
                bestPid = winPid;
                bestClass = cls;
                bestTitleLen = titleLen;
            }

            return true;
        }, IntPtr.Zero);

        foundPid = bestPid;
        foundClass = bestClass;
        foundTitleLen = bestTitleLen;
        return bestHwnd;
    }
}
'@ -ErrorAction Stop
    }
}

function Resolve-AutoHotkey64Exe {
    $candidates = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
        $candidates.Add((Join-Path $env:ProgramFiles 'AutoHotkey\v2\AutoHotkey64.exe'))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2\AutoHotkey64.exe'))
    }
    $programFilesX86 = ${env:ProgramFiles(x86)}
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $candidates.Add((Join-Path $programFilesX86 'AutoHotkey\v2\AutoHotkey64.exe'))
    }

    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }

    $cmd = Get-Command -Name 'AutoHotkey64.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $cmd -and -not [string]::IsNullOrWhiteSpace($cmd.Source) -and (Test-Path -LiteralPath $cmd.Source -PathType Leaf)) {
        return $cmd.Source
    }

    foreach ($regPath in @('HKLM:\SOFTWARE\AutoHotkey', 'HKCU:\SOFTWARE\AutoHotkey')) {
        try {
            if (Test-Path -LiteralPath $regPath) {
                $props = Get-ItemProperty -LiteralPath $regPath -ErrorAction SilentlyContinue
                if ($null -ne $props -and -not [string]::IsNullOrWhiteSpace($props.InstallDir)) {
                    foreach ($rel in @('v2\AutoHotkey64.exe', 'AutoHotkey64.exe')) {
                        $regExe = Join-Path $props.InstallDir $rel
                        if (Test-Path -LiteralPath $regExe -PathType Leaf) {
                            return $regExe
                        }
                    }
                }
            }
        } catch {
        }
    }

    return $null
}

function Send-AhkDaemonIpc {
    param(
        [Parameter(Mandatory = $true)]
        [string]$TargetPath
    )

    $ipcTitle = 'AntigravityBackOfficeAHKDaemon_IPC'
    $ahkExe = Resolve-AutoHotkey64Exe
    $repoRoot = Split-Path -Parent $ScriptDir
    $daemonScript = Join-Path $repoRoot 'ahk_suite\backoffice_daemon.ahk'

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $mode = 'hot'

    try {
        Initialize-AntigravityWin32Type
        $ipcHwnd = [AntigravityWin32Focus]::FindWindowW($null, $ipcTitle)

        if ($ipcHwnd -eq [IntPtr]::Zero) {
            $exeExists = (-not [string]::IsNullOrWhiteSpace($ahkExe)) -and (Test-Path -LiteralPath $ahkExe -PathType Leaf)
            $scriptExists = Test-Path -LiteralPath $daemonScript -PathType Leaf
            if (-not $exeExists -or -not $scriptExists) {
                Write-SidecarLog -Level 'INFO' -Message "Daemon IPC saltato: runtime/script mancante (exeExists=$exeExists, scriptExists=$scriptExists)."
                return $false
            }

            [void][AntigravityWin32Focus]::AllowSetForegroundWindow([AntigravityWin32Focus]::ASFW_ANY)

            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = $ahkExe
            $psi.Arguments = "`"$daemonScript`""
            $psi.WorkingDirectory = Split-Path -Parent $daemonScript
            $psi.UseShellExecute = $false
            $psi.CreateNoWindow = $true
            $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden

            $proc = [System.Diagnostics.Process]::Start($psi)
            if ($null -ne $proc) {
                $proc.Dispose()
            }

            $mode = 'cold_autostart'
            $waitSw = [System.Diagnostics.Stopwatch]::StartNew()
            while ($waitSw.ElapsedMilliseconds -lt 2500) {
                Start-Sleep -Milliseconds 50
                $ipcHwnd = [AntigravityWin32Focus]::FindWindowW($null, $ipcTitle)
                if ($ipcHwnd -ne [IntPtr]::Zero) {
                    break
                }
            }

            if ($ipcHwnd -eq [IntPtr]::Zero) {
                Write-SidecarLog -Level 'WARN' -Message "Daemon IPC timeout: finestra '$ipcTitle' non trovata dopo 2500ms; fallback al flusso standard."
                return $false
            }
        }

        [uint32]$daemonPid = 0
        [void][AntigravityWin32Focus]::GetWindowThreadProcessId($ipcHwnd, [ref]$daemonPid)
        $allowPid = $false
        if ($daemonPid -ne 0) {
            $allowPid = [AntigravityWin32Focus]::AllowSetForegroundWindow([int]$daemonPid)
        }
        $allowAny = [AntigravityWin32Focus]::AllowSetForegroundWindow([AntigravityWin32Focus]::ASFW_ANY)

        $sendResult = [IntPtr]::Zero
        $lastErr = 0
        $payload = "OPEN|$TargetPath"
        $ok = [AntigravityWin32Focus]::TrySendCopyData($ipcHwnd, $payload, [ref]$sendResult, [ref]$lastErr)
        $sw.Stop()

        if ($ok) {
            Write-SidecarLog -Level 'INFO' -Message "Daemon IPC OK | path='$TargetPath' | elapsed=$($sw.ElapsedMilliseconds)ms | mode=$mode | daemonPid=$daemonPid | allowPid=$allowPid | allowAny=$allowAny | sendResult=$($sendResult.ToInt64())"
            return $true
        }

        Write-SidecarLog -Level 'WARN' -Message "Daemon IPC fallito: SendMessageW=0 (err=$lastErr, mode=$mode, daemonPid=$daemonPid, elapsed=$($sw.ElapsedMilliseconds)ms); fallback al flusso standard."
        return $false
    } catch {
        Write-SidecarLog -Level 'WARN' -Message "Daemon IPC eccezione ($($_.Exception.Message)) | fallback al flusso standard."
        return $false
    }
}

function Focus-AntigravityWindow {
    Initialize-AntigravityWin32Type

    $allProcs = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue)
    if ($allProcs.Count -eq 0) {
        Write-SidecarLog -Level 'WARN' -Message 'Focus Win32: nessun processo Antigravity in esecuzione.'
        return [int64]0
    }

    [uint32[]]$pids = @($allProcs | ForEach-Object { [uint32]$_.Id })
    $targetPid = [uint32]0
    $targetClass = ''
    $targetTitleLen = 0
    $hwnd = [AntigravityWin32Focus]::FindBestAntigravityWindow($pids, [ref]$targetPid, [ref]$targetClass, [ref]$targetTitleLen)

    if ($hwnd -eq [IntPtr]::Zero) {
        $fallbackProcs = @(
            $allProcs |
            Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } |
            Sort-Object @{ Expression = { -not [string]::IsNullOrWhiteSpace($_.MainWindowTitle) }; Descending = $true }, Id
        )
        if ($fallbackProcs.Count -eq 0) {
            Write-SidecarLog -Level 'WARN' -Message 'Focus Win32: nessuna finestra principale Antigravity trovata (EnumWindows vuoto e MainWindowHandle=0).'
            return [int64]0
        }
        $targetProc = $fallbackProcs[0]
        $hwnd = $targetProc.MainWindowHandle
        $targetPid = [uint32]$targetProc.Id
        $targetClass = 'MainWindowHandleFallback'
        $targetTitleLen = if ($targetProc.MainWindowTitle) { $targetProc.MainWindowTitle.Length } else { 0 }
    }

    # 1. SW_RESTORE se iconizzata
    if ([AntigravityWin32Focus]::IsIconic($hwnd)) {
        [void][AntigravityWin32Focus]::ShowWindow($hwnd, [AntigravityWin32Focus]::SW_RESTORE)
    }

    # 2. AllowSetForegroundWindow(-1)
    [void][AntigravityWin32Focus]::AllowSetForegroundWindow([AntigravityWin32Focus]::ASFW_ANY)

    $currTid = [AntigravityWin32Focus]::GetCurrentThreadId()
    $fgHwnd = [AntigravityWin32Focus]::GetForegroundWindow()
    $fgPid = [uint32]0
    $fgTid = if ($fgHwnd -ne [IntPtr]::Zero) {
        [AntigravityWin32Focus]::GetWindowThreadProcessId($fgHwnd, [ref]$fgPid)
    } else {
        [uint32]0
    }
    $resolvedPid = [uint32]0
    $targetTid = [AntigravityWin32Focus]::GetWindowThreadProcessId($hwnd, [ref]$resolvedPid)

    $attachedFg = $false
    $attachedTarget = $false
    $focused = $false

    try {
        # 3. AttachThreadInput verso foreground thread e target thread
        if ($fgTid -ne 0 -and $fgTid -ne $currTid) {
            $attachedFg = [AntigravityWin32Focus]::AttachThreadInput($currTid, $fgTid, $true)
        }
        if ($targetTid -ne 0 -and $targetTid -ne $currTid -and $targetTid -ne $fgTid) {
            $attachedTarget = [AntigravityWin32Focus]::AttachThreadInput($currTid, $targetTid, $true)
        }

        # 4. Sblocco LockSetForegroundWindow tramite VK_MENU extended down/up
        [AntigravityWin32Focus]::keybd_event(0x12, 0, 0x0001, [UIntPtr]::Zero)
        [AntigravityWin32Focus]::keybd_event(0x12, 0, 0x0003, [UIntPtr]::Zero)

        # 5. Toggle TOPMOST -> NOTOPMOST per forzare z-order sopra Explorer
        $swpFlags = [AntigravityWin32Focus]::SWP_NOMOVE -bor [AntigravityWin32Focus]::SWP_NOSIZE -bor [AntigravityWin32Focus]::SWP_SHOWWINDOW
        [void][AntigravityWin32Focus]::SetWindowPos($hwnd, [AntigravityWin32Focus]::HWND_TOPMOST, 0, 0, 0, 0, $swpFlags)
        [void][AntigravityWin32Focus]::SetWindowPos($hwnd, [AntigravityWin32Focus]::HWND_NOTOPMOST, 0, 0, 0, 0, $swpFlags)

        # 6. BringWindowToTop + SetForegroundWindow
        [void][AntigravityWin32Focus]::BringWindowToTop($hwnd)
        $focused = [AntigravityWin32Focus]::SetForegroundWindow($hwnd)
    } finally {
        if ($attachedTarget) {
            [void][AntigravityWin32Focus]::AttachThreadInput($currTid, $targetTid, $false)
        }
        if ($attachedFg) {
            [void][AntigravityWin32Focus]::AttachThreadInput($currTid, $fgTid, $false)
        }
    }

    # 7. Verifica reale che il foreground window appartenga al target HWND
    $verifiedForeground = ([AntigravityWin32Focus]::GetForegroundWindow() -eq $hwnd)
    $hwndValue = [int64]$hwnd.ToInt64()
    Write-SidecarLog -Level 'INFO' -Message "Focus Win32 Antigravity eseguito | pid=$targetPid | hwnd=$hwndValue | class=$targetClass | titleLen=$targetTitleLen | SetForegroundWindow=$focused | VerifiedForeground=$verifiedForeground"
    return $hwndValue
}

# 1. Parsing argomenti (supporta -FilePath, argomenti posizionali $Files e flag CLI --open-browser-if-no-client / --no-focus oltre a [switch])
$rawFiles = New-Object System.Collections.Generic.List[string]
if ($FilePath) {
    foreach ($fp in @($FilePath)) {
        if (-not [string]::IsNullOrWhiteSpace($fp)) {
            $rawFiles.Add($fp)
        }
    }
}
if ($Files) {
    foreach ($f in @($Files)) {
        if (-not [string]::IsNullOrWhiteSpace($f)) {
            $rawFiles.Add($f)
        }
    }
}

$candidateArgs = New-Object System.Collections.Generic.List[string]
foreach ($arg in $rawFiles) {
    if ([string]::IsNullOrWhiteSpace($arg)) { continue }
    $trimmed = $arg.Trim()
    if ($trimmed -eq '--open-browser-if-no-client' -or $trimmed -eq '-OpenBrowserIfNoClient') {
        $OpenBrowserIfNoClient = $true
        continue
    }
    if ($trimmed -eq '--no-focus' -or $trimmed -eq '-NoFocus') {
        $NoFocus = $true
        continue
    }
    if ($trimmed -eq '--skip-ahuia' -or $trimmed -eq '-SkipAhuia') {
        $SkipAhuia = $true
        continue
    }
    $candidateArgs.Add($trimmed)
}

# 2. Risoluzione e validazione dei percorsi file passati da SendTo
$resolvedFiles = New-Object System.Collections.Generic.List[string]
foreach ($raw in $candidateArgs) {
    $clean = $raw.Trim('"')
    if ([string]::IsNullOrWhiteSpace($clean)) { continue }

    $fullPath = $null
    try {
        if (Test-Path -LiteralPath $clean -PathType Leaf) {
            $fullPath = (Get-Item -LiteralPath $clean).FullName
        } else {
            if ([System.IO.Path]::IsPathRooted($clean)) {
                $candidateFull = [System.IO.Path]::GetFullPath($clean)
            } else {
                $candidateFull = [System.IO.Path]::GetFullPath((Join-Path (Get-Location).ProviderPath $clean))
            }
            if (Test-Path -LiteralPath $candidateFull -PathType Leaf) {
                $fullPath = $candidateFull
            }
        }
    } catch {
        Write-SidecarLog -Level 'WARN' -Message "Impossibile risolvere il percorso '$clean': $($_.Exception.Message)"
    }

    if ($fullPath) {
        $resolvedFiles.Add($fullPath)
    } else {
        Write-SidecarLog -Level 'WARN' -Message "Percorso ignorato (non esiste o non e un file): '$clean'"
    }
}

if ($resolvedFiles.Count -eq 0) {
    Write-SidecarLog -Level 'ERROR' -Message 'Nessun file valido passato a send_to_sidecar.ps1. Uscita con codice 1.'
    exit 1
}

# Priorita al singolo file: prendi il primo file valido passato
$target = $resolvedFiles[0]
if ($resolvedFiles.Count -gt 1) {
    Write-SidecarLog -Level 'INFO' -Message "Ricevuti $($resolvedFiles.Count) file; apertura prioritaria del primo file: $target"
}

# 3. Verifica / avvio silenzioso del Sidecar :3016
if (-not (Test-SidecarAlive -TimeoutSec 1)) {
    Write-SidecarLog -Level 'INFO' -Message 'Sidecar :3016 non risponde. Tentativo di avvio silenzioso...'
    if (-not (Start-SidecarSilently)) {
        Write-SidecarLog -Level 'ERROR' -Message 'Sidecar :3016 non raggiungibile dopo 4s di attesa. Uscita con codice 2.'
        exit 2
    }
}

# 4. Canale veloce IPC verso demone AHK (se non -NoFocus e non -SkipAhuia) o fallback focus + open_sidecar_pane.ahk
if (-not $NoFocus -and -not $SkipAhuia) {
    if (Send-AhkDaemonIpc -TargetPath $target) {
        exit 0
    }
}

$antigravityHwnd = [int64]0
if (-not $NoFocus) {
    try {
        $antigravityHwnd = [int64](Focus-AntigravityWindow)
    } catch {
        Write-SidecarLog -Level 'WARN' -Message "Focus Win32 Antigravity non riuscito: $($_.Exception.Message)"
        $antigravityHwnd = [int64]0
    }

    if (-not $SkipAhuia) {
        $ahkExe = Resolve-AutoHotkey64Exe
        $ahkExeExists = (-not [string]::IsNullOrWhiteSpace($ahkExe)) -and (Test-Path -LiteralPath $ahkExe -PathType Leaf)
        $ahkScript = Join-Path $ScriptDir 'open_sidecar_pane.ahk'
        if (-not (Test-Path -LiteralPath $ahkScript -PathType Leaf)) {
            $ahkFallback = Join-Path (Join-Path $ScriptDir 'win11_context_menu') 'open_sidecar_pane.ahk'
            if (Test-Path -LiteralPath $ahkFallback -PathType Leaf) {
                $ahkScript = $ahkFallback
            }
        }

        if ($antigravityHwnd -gt 0 -and (Test-Path -LiteralPath $ahkScript -PathType Leaf) -and $ahkExeExists) {
            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = $ahkExe
            $psi.Arguments = "`"$ahkScript`" -hwnd $antigravityHwnd"
            $psi.UseShellExecute = $false
            $psi.CreateNoWindow = $true
            $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden

            $ahkSw = [System.Diagnostics.Stopwatch]::StartNew()
            $ahkProc = $null
            try {
                $ahkProc = [System.Diagnostics.Process]::Start($psi)
                if ($null -ne $ahkProc) {
                    $exited = $ahkProc.WaitForExit(7000)
                    $ahkElapsedMs = $ahkSw.ElapsedMilliseconds
                    if (-not $exited) {
                        try { $ahkProc.Kill() } catch {}
                        Write-SidecarLog -Level 'WARN' -Message "AHK timeout (>7000ms, elapsed=${ahkElapsedMs}ms) per open_sidecar_pane.ahk | hwnd=$antigravityHwnd"
                    } else {
                        $ahkExitCode = $ahkProc.ExitCode
                        Write-SidecarLog -Level 'INFO' -Message "AHK exit=$ahkExitCode elapsed=${ahkElapsedMs}ms | hwnd=$antigravityHwnd"
                        if ($ahkExitCode -eq 0) {
                            Start-Sleep -Milliseconds 150
                        }
                    }
                }
            } catch {
                Write-SidecarLog -Level 'WARN' -Message "Errore avvio/attesa AHK open_sidecar_pane.ahk: $($_.Exception.Message)"
            } finally {
                if ($null -ne $ahkProc) {
                    $ahkProc.Dispose()
                }
            }
        } else {
            Write-SidecarLog -Level 'INFO' -Message "AHK saltato | hwnd=$antigravityHwnd | scriptExists=$(Test-Path -LiteralPath $ahkScript -PathType Leaf) | exeExists=$ahkExeExists"
        }
    } else {
        Write-SidecarLog -Level 'INFO' -Message '-SkipAhuia/--skip-ahuia attivo: esecuzione open_sidecar_pane.ahk saltata.'
    }
} else {
    Write-SidecarLog -Level 'INFO' -Message '-NoFocus/--no-focus attivo: focus Win32 Antigravity e apertura pannello AHK saltati.'
}

# 5. Invio POST /api/navigate in UTF-8 rigoroso (byte[] per compatibilita PowerShell 5.1)
try {
    $payloadObj = [ordered]@{
        path           = $target
        persistPending = $true
    }
    $payloadJson = $payloadObj | ConvertTo-Json -Compress
    $payloadBytes = [System.Text.Encoding]::UTF8.GetBytes($payloadJson)

    $response = Invoke-RestMethod `
        -Method Post `
        -Uri "$BaseUrl/api/navigate" `
        -ContentType 'application/json; charset=utf-8' `
        -Body $payloadBytes `
        -TimeoutSec 3

    $navigateOk  = ($null -ne $response) -and (($null -eq $response.PSObject.Properties['ok']) -or [bool]$response.ok)
    $clientCount = if ($null -ne $response.clients) { [int]$response.clients } else { 0 }
    $navUrl      = if ($response.url) { [string]$response.url } else { '/' }

    Write-SidecarLog -Level 'INFO' -Message "Navigate OK | target='$target' | url='$navUrl' | clients=$clientCount | pending=$($response.pending)"

    if ($clientCount -eq 0) {
        if ($OpenBrowserIfNoClient) {
            $fullNavUrl = "$BaseUrl$navUrl"
            Start-Process -FilePath $fullNavUrl | Out-Null
            Write-SidecarLog -Level 'INFO' -Message "clients=0 e -OpenBrowserIfNoClient attivo: aperto $fullNavUrl nel browser predefinito."
        } else {
            Write-SidecarLog -Level 'INFO' -Message "clients=0: nessun minibrowser/tab :3016 aperto in Antigravity (evento SSE navigate_to senza destinatari). Nessun browser esterno lanciato (default)."
        }
    } elseif (-not $navigateOk) {
        Write-SidecarLog -Level 'WARN' -Message "Navigate ha restituito ok=false per '$target'."
    }

    exit 0
} catch {
    Write-SidecarLog -Level 'ERROR' -Message "Errore POST /api/navigate per '$target': $($_.Exception.Message)"
    exit 3
}
