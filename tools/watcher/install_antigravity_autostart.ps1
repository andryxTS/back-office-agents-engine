<#
.SYNOPSIS
    Installa, verifica o rimuove l'avvio automatico in Tray Icon di Antigravity 2.0 al login Windows.
.DESCRIPTION
    Crea "AntigravityTrayAutostart.lnk" nella cartella Startup dell'utente corrente, puntando a:
      pythonw.exe "<repo>\tools\watcher\launch_antigravity_tray_hidden.pyw"
    (fallback powershell.exe -WindowStyle Hidden se pythonw.exe non e' disponibile),
    così all'accensione/login di Windows Antigravity parte in background nella Tray Icon
    senza console flash né dipendenze VBS/WSH.
.PARAMETER Uninstall
    Rimuove il collegamento AntigravityTrayAutostart.lnk dalla cartella Startup.
.PARAMETER Status
    Restituisce lo stato corrente in JSON (installed, antigravity_exe, run_in_background, ready_for_tray).
#>
[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$Status
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$ScriptDir = if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$StartupDir = [Environment]::GetFolderPath('Startup')
if ([string]::IsNullOrWhiteSpace($StartupDir) -and -not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
    $StartupDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
}
if ([string]::IsNullOrWhiteSpace($StartupDir)) {
    throw "Impossibile determinare la cartella Startup dell'utente."
}

$ShortcutPath = Join-Path $StartupDir 'AntigravityTrayAutostart.lnk'
$LauncherScript = Join-Path $ScriptDir 'launch_antigravity_tray_hidden.pyw'
$PsScript = Join-Path $ScriptDir 'start_antigravity_tray.ps1'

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
    return $null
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
        if ($null -eq $obj) { return $false }
        $prop = $obj.PSObject.Properties['runInBackground']
        if ($null -eq $prop -or $null -eq $prop.Value) { return $false }
        if ($prop.Value -is [bool]) { return [bool]$prop.Value }
        return ([string]$prop.Value).Trim().ToLowerInvariant() -eq 'true'
    } catch {
        return $false
    }
}

$antigravityExe = Resolve-AntigravityExe
$runInBg = Test-AntigravityRunInBackground

if ($Status) {
    $installed = Test-Path -LiteralPath $ShortcutPath -PathType Leaf
    $usesVbs = $false
    if ($installed) {
        $wshChk = $null
        $scChk = $null
        try {
            $wshChk = New-Object -ComObject WScript.Shell
            $scChk = $wshChk.CreateShortcut($ShortcutPath)
            $cmdChk = (([string]$scChk.TargetPath) + ' ' + ([string]$scChk.Arguments)).ToLowerInvariant()
            if ($cmdChk -match 'wscript|\.vbs') { $usesVbs = $true }
        } catch {
        } finally {
            try { if ($null -ne $scChk -and [System.Runtime.InteropServices.Marshal]::IsComObject($scChk)) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($scChk) } } catch {}
            try { if ($null -ne $wshChk -and [System.Runtime.InteropServices.Marshal]::IsComObject($wshChk)) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wshChk) } } catch {}
        }
    }
    [PSCustomObject]@{
        ok                = $true
        installed         = $installed
        uses_vbs          = $usesVbs
        shortcut_path     = $ShortcutPath
        launcher_script   = $LauncherScript
        ps_script         = $PsScript
        antigravity_exe   = $antigravityExe
        run_in_background = $runInBg
        ready_for_tray    = ($installed -and (-not $usesVbs) -and $runInBg -and -not [string]::IsNullOrWhiteSpace($antigravityExe))
    } | ConvertTo-Json -Depth 4
    exit 0
}

if ($Uninstall) {
    if (Test-Path -LiteralPath $ShortcutPath) {
        Remove-Item -LiteralPath $ShortcutPath -Force
        Write-Host "Collegamento Startup rimosso: $ShortcutPath"
    } else {
        Write-Host "Collegamento Startup non presente: $ShortcutPath"
    }
    exit 0
}

if (-not (Test-Path -LiteralPath $PsScript -PathType Leaf)) {
    throw "Script PowerShell non trovato: $PsScript"
}
if ([string]::IsNullOrWhiteSpace($antigravityExe)) {
    Write-Warning "Antigravity.exe non rilevato nei percorsi standard (%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe)."
}

if (-not (Test-Path -LiteralPath $StartupDir -PathType Container)) {
    New-Item -ItemType Directory -Path $StartupDir -Force | Out-Null
}

$pythonwExe = Resolve-PythonwExe
if ($pythonwExe -and (Test-Path -LiteralPath $LauncherScript -PathType Leaf)) {
    $targetPath = $pythonwExe
    $targetArgs = "`"$LauncherScript`""
} else {
    $psExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $psExe -PathType Leaf)) { $psExe = 'powershell.exe' }
    $targetPath = $psExe
    $targetArgs = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PsScript`""
}

$wshShell = $null
$shortcut = $null
try {
    $wshShell = New-Object -ComObject WScript.Shell
    $shortcut = $wshShell.CreateShortcut($ShortcutPath)
    $shortcut.TargetPath = $targetPath
    $shortcut.Arguments = $targetArgs
    $shortcut.WorkingDirectory = $ScriptDir
    $shortcut.Description = 'Antigravity 2.0 — Avvio automatico in Tray Icon (Back-Office Sidecar)'
    $shortcut.WindowStyle = 7
    if (-not [string]::IsNullOrWhiteSpace($antigravityExe)) {
        $shortcut.IconLocation = "$antigravityExe,0"
    }
    $shortcut.Save()
} finally {
    try {
        if ($null -ne $shortcut -and [System.Runtime.InteropServices.Marshal]::IsComObject($shortcut)) {
            [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shortcut)
        }
    } catch {
    }
    try {
        if ($null -ne $wshShell -and [System.Runtime.InteropServices.Marshal]::IsComObject($wshShell)) {
            [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wshShell)
        }
    } catch {
    }
}

Write-Host "Collegamento Startup installato: $ShortcutPath -> $targetPath $targetArgs"
if ($runInBg) {
    Write-Host "OK: 'Run in background' risulta attivo in Antigravity (app_storage.json)." -ForegroundColor Green
} else {
    Write-Warning "AZIONE RICHIESTA SU ANTIGRAVITY: apri Settings -> Preferences -> General e attiva 'Run in background', altrimenti al login Antigravity resterà minimizzato invece di nascondersi nella Tray Icon."
}

exit 0
