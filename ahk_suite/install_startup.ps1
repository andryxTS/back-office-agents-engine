<#
.SYNOPSIS
    Installa o rimuove il collegamento in Avvio Automatico di Windows per il demone AHK Back-Office Suite.
.DESCRIPTION
    Crea "BackOfficeSuiteAHK.lnk" nella cartella Startup dell'utente corrente, puntando a:
      <AutoHotkey64.exe> "<repo>\ahk_suite\backoffice_daemon.ahk"
.PARAMETER Uninstall
    Se specificato, rimuove il collegamento BackOfficeSuiteAHK.lnk dalla cartella Startup.
#>
[CmdletBinding()]
param(
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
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
    if ($null -ne $cmd -and $null -ne $cmd.PSObject.Properties['Source']) {
        $cmdSource = [string]$cmd.Source
        if (-not [string]::IsNullOrWhiteSpace($cmdSource) -and (Test-Path -LiteralPath $cmdSource -PathType Leaf)) {
            return $cmdSource
        }
    }

    foreach ($regPath in @('HKLM:\SOFTWARE\AutoHotkey', 'HKCU:\SOFTWARE\AutoHotkey')) {
        try {
            if (Test-Path -LiteralPath $regPath) {
                $props = Get-ItemProperty -LiteralPath $regPath -ErrorAction SilentlyContinue
                $installDirProp = if ($null -ne $props) { $props.PSObject.Properties['InstallDir'] } else { $null }
                $installDir = if ($null -ne $installDirProp) { [string]$installDirProp.Value } else { $null }
                if (-not [string]::IsNullOrWhiteSpace($installDir)) {
                    foreach ($rel in @('v2\AutoHotkey64.exe', 'AutoHotkey64.exe')) {
                        $regExe = Join-Path $installDir $rel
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

$ScriptDir = if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$StartupDir = [Environment]::GetFolderPath('Startup')
if ([string]::IsNullOrWhiteSpace($StartupDir) -and -not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
    $StartupDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
}
if ([string]::IsNullOrWhiteSpace($StartupDir)) {
    throw "Impossibile determinare la cartella Startup dell'utente."
}
$ShortcutPath = Join-Path $StartupDir 'BackOfficeSuiteAHK.lnk'
$DaemonScript = Join-Path $ScriptDir 'backoffice_daemon.ahk'
$DockShortcutPath = Join-Path $StartupDir 'AntigravityDockAHK.lnk'
$DockScript = Join-Path $ScriptDir 'antigravity_dock.ahk'

if ($Uninstall) {
    foreach ($lnk in @($ShortcutPath, $DockShortcutPath)) {
        if (Test-Path -LiteralPath $lnk) {
            Remove-Item -LiteralPath $lnk -Force
            Write-Host "Collegamento rimosso: $lnk"
        } else {
            Write-Host "Collegamento non presente: $lnk"
        }
    }
    exit 0
}

$AhkExe = Resolve-AutoHotkey64Exe
if ([string]::IsNullOrWhiteSpace($AhkExe) -or -not (Test-Path -LiteralPath $AhkExe -PathType Leaf)) {
    $msg = @"
AutoHotkey v2 (AutoHotkey64.exe) non trovato sul sistema.
Installare AutoHotkey v2 prima di eseguire l'installazione in Startup:
  - Tramite winget: winget install AutoHotkey.AutoHotkey
  - Oppure dal sito ufficiale: https://www.autohotkey.com/
"@
    Write-Host $msg -ForegroundColor Red
    throw "AutoHotkey64.exe non trovato. Installare AutoHotkey v2 e riprovare."
}

if (-not (Test-Path -LiteralPath $DaemonScript -PathType Leaf)) {
    throw "Script demone non trovato in: $DaemonScript"
}
if (-not (Test-Path -LiteralPath $DockScript -PathType Leaf)) {
    throw "Script dock non trovato in: $DockScript"
}

if (-not (Test-Path -LiteralPath $StartupDir -PathType Container)) {
    New-Item -ItemType Directory -Path $StartupDir -Force | Out-Null
}

function New-AhkStartupShortcut {
    param(
        [string]$LinkPath,
        [string]$TargetExe,
        [string]$ScriptPath,
        [string]$WorkDir,
        [string]$Description
    )
    $wshShell = $null
    $shortcut = $null
    try {
        $wshShell = New-Object -ComObject WScript.Shell
        $shortcut = $wshShell.CreateShortcut($LinkPath)
        $shortcut.TargetPath = $TargetExe
        $shortcut.Arguments = "`"$ScriptPath`""
        $shortcut.WorkingDirectory = $WorkDir
        $shortcut.Description = $Description
        $shortcut.WindowStyle = 1

        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            $antigravityExe = Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'
            if (Test-Path -LiteralPath $antigravityExe -PathType Leaf) {
                $shortcut.IconLocation = "$antigravityExe,0"
            }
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
}

New-AhkStartupShortcut -LinkPath $ShortcutPath -TargetExe $AhkExe -ScriptPath $DaemonScript -WorkDir $ScriptDir -Description 'Back-Office Agents Suite — Demone AHK'
Write-Host "Collegamento Startup installato: $ShortcutPath -> $AhkExe `"$DaemonScript`""

New-AhkStartupShortcut -LinkPath $DockShortcutPath -TargetExe $AhkExe -ScriptPath $DockScript -WorkDir $ScriptDir -Description 'Antigravity Dock — Gestione Finestre e Split Laterale'
Write-Host "Collegamento Startup installato: $DockShortcutPath -> $AhkExe `"$DockScript`""

$runningCmds = @()
try {
    $runningCmds = @(Get-CimInstance Win32_Process -Filter "Name='AutoHotkey64.exe'" -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.CommandLine })
} catch {
}

foreach ($entry in @(
    @{ Name = 'backoffice_daemon.ahk'; Path = $DaemonScript },
    @{ Name = 'antigravity_dock.ahk';  Path = $DockScript }
)) {
    $isRunning = $false
    foreach ($cmdLine in $runningCmds) {
        if ($cmdLine -like "*$($entry.Name)*") {
            $isRunning = $true
            break
        }
    }
    if (-not $isRunning) {
        try {
            Start-Process -FilePath $AhkExe -ArgumentList "`"$($entry.Path)`"" -WorkingDirectory $ScriptDir -ErrorAction Stop
            Write-Host "Script AHK avviato: $($entry.Path)"
        } catch {
            Write-Host "AVVISO: impossibile avviare $($entry.Name): $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
}

$osBuild = 0
try {
    $cvBuild = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue).CurrentBuild
    if ($cvBuild) { $osBuild = [int]$cvBuild }
} catch {
}
if ($osBuild -le 0) {
    try { $osBuild = [int][Environment]::OSVersion.Version.Build } catch { $osBuild = 0 }
}

if ($osBuild -gt 0 -and $osBuild -lt 22621) {
    $legacyScript = Join-Path (Split-Path -Parent $ScriptDir) 'tools\promote_tray_icons_legacy.py'
    $pyReal = $null
    $pyCandidates = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:BACKOFFICE_PYTHON)) {
        $pyCandidates.Add([string]$env:BACKOFFICE_PYTHON)
    }
    foreach ($ver in @('Python312', 'Python313', 'Python311', 'Python310')) {
        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            $pyCandidates.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\$ver\python.exe"))
        }
        if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
            $pyCandidates.Add((Join-Path $env:ProgramFiles "$ver\python.exe"))
        }
    }
    foreach ($cand in $pyCandidates) {
        if ($cand -and ($cand -notmatch 'WindowsApps') -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
            $pyReal = $cand
            break
        }
    }
    if (-not $pyReal) {
        $pyCmds = @(Get-Command -Name 'python.exe','python' -All -ErrorAction SilentlyContinue)
        foreach ($cmd in $pyCmds) {
            if ($null -ne $cmd -and $null -ne $cmd.PSObject.Properties['Source']) {
                $src = [string]$cmd.Source
                if ($src -and ($src -notmatch 'WindowsApps') -and (Test-Path -LiteralPath $src -PathType Leaf)) {
                    $pyReal = $src
                    break
                }
            }
        }
    }
    if ($pyReal -and (Test-Path -LiteralPath $legacyScript -PathType Leaf)) {
        try {
            $legacyOut = & $pyReal $legacyScript --json 2>&1
            Write-Host "Tray icons legacy (Build $osBuild): $legacyOut"
        } catch {
            Write-Host "INFO: Windows Build $osBuild (< 22621): promozione automatica tray non riuscita ($($_.Exception.Message)). Usa Impostazioni -> Barra delle applicazioni -> Overflow dell'angolo della barra delle applicazioni."
        }
    } else {
        Write-Host "INFO: Windows Build $osBuild (< 22621): NotifyIconSettings non disponibile. Per fissare le icone tray usa Impostazioni -> Barra delle applicazioni -> Overflow dell'angolo della barra delle applicazioni."
    }
} else {
$notifyBase = 'HKCU:\Control Panel\NotifyIconSettings'
$daemonHandled = $false
$dockHandled = $false
try {
    for ($attempt = 1; $attempt -le 12; $attempt++) {
        if (Test-Path -LiteralPath $notifyBase) {
            Get-ChildItem -LiteralPath $notifyBase -ErrorAction SilentlyContinue | ForEach-Object {
                try {
                    $props = Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue
                    if ($null -ne $props) {
                        $exeProp = $props.PSObject.Properties['ExecutablePath']
                        $tooltipProp = $props.PSObject.Properties['InitialTooltip']
                        $uidProp = $props.PSObject.Properties['UID']

                        $exeVal = if ($null -ne $exeProp -and $null -ne $exeProp.Value) { [string]$exeProp.Value } else { '' }
                        $tooltipVal = if ($null -ne $tooltipProp -and $null -ne $tooltipProp.Value) { [string]$tooltipProp.Value } else { '' }
                        $uidVal = if ($null -ne $uidProp -and $null -ne $uidProp.Value) { [string]$uidProp.Value } else { '' }

                        if ($exeVal -like '*AutoHotkey64.exe*' -and
                            ($tooltipVal -like '*Back-Office Agents Suite*' -or $uidVal -eq '16975')) {
                            Set-ItemProperty -LiteralPath $_.PSPath -Name 'IsPromoted' -Value 0 -Type DWord -ErrorAction Stop
                            Write-Host "Tray icon in overflow (IsPromoted=0): $($_.PSChildName) [$tooltipVal]"
                            $daemonHandled = $true
                        } elseif ($exeVal -like '*AutoHotkey64.exe*' -and
                            ($tooltipVal -like '*Antigravity Dock*' -or $uidVal -eq '16977')) {
                            Set-ItemProperty -LiteralPath $_.PSPath -Name 'IsPromoted' -Value 1 -Type DWord -ErrorAction Stop
                            Write-Host "Tray icon sempre visibile (IsPromoted=1): $($_.PSChildName) [$tooltipVal]"
                            $dockHandled = $true
                        }
                    }
                } catch {
                }
            }
        }
        if ($daemonHandled -and $dockHandled) {
            break
        }
        if ($attempt -lt 12) {
            Start-Sleep -Milliseconds 500
        }
    }
} catch {
}
}

exit 0
