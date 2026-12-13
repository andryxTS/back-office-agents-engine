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

$notifyBase = 'HKCU:\Control Panel\NotifyIconSettings'
try {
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
                    } elseif ($exeVal -like '*AutoHotkey64.exe*' -and
                        ($tooltipVal -like '*Antigravity Dock*' -or $uidVal -eq '16977')) {
                        Set-ItemProperty -LiteralPath $_.PSPath -Name 'IsPromoted' -Value 1 -Type DWord -ErrorAction Stop
                        Write-Host "Tray icon sempre visibile (IsPromoted=1): $($_.PSChildName) [$tooltipVal]"
                    }
                }
            } catch {
            }
        }
    }
} catch {
}

exit 0
