[CmdletBinding()]
param(
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PywPath = Join-Path $ScriptDir 'Avvia_Assistenza_Remota.pyw'
$GuiScript = Join-Path $ScriptDir 'gui_server.mjs'
$DesktopDir = [Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $DesktopDir 'Assistenza Remota Back-Office.lnk'

function Resolve-PythonwExe {
    $cands = New-Object System.Collections.Generic.List[string]
    foreach ($ver in @('Python312', 'Python313', 'Python311', 'Python310')) {
        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            $cands.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\$ver\pythonw.exe"))
        }
        if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
            $cands.Add((Join-Path $env:ProgramFiles "$ver\pythonw.exe"))
        }
    }
    foreach ($c in $cands) {
        if ((Test-Path -LiteralPath $c -PathType Leaf) -and ($c -notmatch 'WindowsApps')) {
            return $c
        }
    }
    $cmds = @(Get-Command -Name 'pythonw.exe' -All -ErrorAction SilentlyContinue)
    foreach ($cmd in $cmds) {
        if ($null -ne $cmd -and $null -ne $cmd.PSObject.Properties['Source']) {
            $src = [string]$cmd.Source
            if ((Test-Path -LiteralPath $src -PathType Leaf) -and ($src -notmatch 'WindowsApps')) {
                return $src
            }
        }
    }
    return $null
}

if (-not (Test-Path -LiteralPath $PywPath -PathType Leaf)) {
    $msg = "File launcher non trovato: $PywPath"
    if ($Json) {
        @{ ok = $false; error = $msg } | ConvertTo-Json -Compress
    } else {
        Write-Error $msg
    }
    exit 1
}

try {
    $pythonwExe = Resolve-PythonwExe
    $wsh = New-Object -ComObject WScript.Shell
    $sc = $wsh.CreateShortcut($ShortcutPath)
    if ($pythonwExe) {
        $sc.TargetPath = $pythonwExe
        $sc.Arguments = "`"$PywPath`""
    } else {
        $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        if (-not (Test-Path -LiteralPath $psExe -PathType Leaf)) { $psExe = 'powershell.exe' }
        $sc.TargetPath = $psExe
        $sc.Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"`$psi=New-Object System.Diagnostics.ProcessStartInfo; `$psi.FileName='node.exe'; `$psi.Arguments='`"$GuiScript`"'; `$psi.WorkingDirectory='$ScriptDir'; `$psi.UseShellExecute=`$false; `$psi.CreateNoWindow=`$true; [void][System.Diagnostics.Process]::Start(`$psi)`""
    }
    $sc.WorkingDirectory = $ScriptDir
    $sc.WindowStyle = 7
    $sc.Description = 'Avvia Assistenza Remota Back-Office Suite'
    $sc.IconLocation = "$env:SystemRoot\System32\shell32.dll,18"
    $sc.Save()

    if ($Json) {
        @{ ok = $true; path = $ShortcutPath } | ConvertTo-Json -Compress
    } else {
        Write-Host "Collegamento creato: $ShortcutPath"
    }
    exit 0
} catch {
    if ($Json) {
        @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
    } else {
        Write-Error $_.Exception.Message
    }
    exit 1
}
