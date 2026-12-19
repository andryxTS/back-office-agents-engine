<#
.SYNOPSIS
    Installa, verifica o rimuove l'avvio automatico in Tray Icon di Antigravity 2.0 al login Windows.
.DESCRIPTION
    Crea "AntigravityTrayAutostart.lnk" nella cartella Startup dell'utente corrente, puntando a:
      wscript.exe //B //NoLogo "<repo>\tools\watcher\launch_antigravity_tray_hidden.vbs"
    così all'accensione/login di Windows Antigravity parte in background nella Tray Icon
    senza console flash, avviando subito il sidecar backoffice_watcher e il Presence Lease.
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
$VbsScript = Join-Path $ScriptDir 'launch_antigravity_tray_hidden.vbs'
$PsScript = Join-Path $ScriptDir 'start_antigravity_tray.ps1'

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
    [PSCustomObject]@{
        ok                = $true
        installed         = $installed
        shortcut_path     = $ShortcutPath
        vbs_script        = $VbsScript
        ps_script         = $PsScript
        antigravity_exe   = $antigravityExe
        run_in_background = $runInBg
        ready_for_tray    = ($installed -and $runInBg -and -not [string]::IsNullOrWhiteSpace($antigravityExe))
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

if (-not (Test-Path -LiteralPath $VbsScript -PathType Leaf)) {
    throw "Wrapper VBS non trovato: $VbsScript"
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

$wscriptExe = Join-Path $env:WINDIR 'System32\wscript.exe'
if (-not (Test-Path -LiteralPath $wscriptExe -PathType Leaf)) {
    $wscriptExe = 'wscript.exe'
}

$wshShell = $null
$shortcut = $null
try {
    $wshShell = New-Object -ComObject WScript.Shell
    $shortcut = $wshShell.CreateShortcut($ShortcutPath)
    $shortcut.TargetPath = $wscriptExe
    $shortcut.Arguments = "//B //NoLogo `"$VbsScript`""
    $shortcut.WorkingDirectory = $ScriptDir
    $shortcut.Description = 'Antigravity 2.0 — Avvio automatico in Tray Icon (Back-Office Sidecar)'
    $shortcut.WindowStyle = 1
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

Write-Host "Collegamento Startup installato: $ShortcutPath -> $wscriptExe //B //NoLogo `"$VbsScript`""
if ($runInBg) {
    Write-Host "OK: 'Run in background' risulta attivo in Antigravity (app_storage.json)." -ForegroundColor Green
} else {
    Write-Warning "AZIONE RICHIESTA SU ANTIGRAVITY: apri Settings -> Preferences -> General e attiva 'Run in background', altrimenti al login Antigravity resterà minimizzato invece di nascondersi nella Tray Icon."
}

exit 0
