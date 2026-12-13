<#
.SYNOPSIS
    Crea (o rimuove) il collegamento "Allega in Antigravity" nel Menu Start (pinnabile su Taskbar)
    e opzionalmente sul Desktop (per Drag & Drop diretto su icona).
.PARAMETER Desktop
    Crea il collegamento anche sul Desktop dell'utente.
.PARAMETER Uninstall
    Rimuove i collegamenti creati.
#>
[CmdletBinding()]
param(
    [switch]$Desktop,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$VbsPath = Join-Path $ScriptDir 'send_to_chat.vbs'
$ShortcutName = 'Allega in Antigravity.lnk'

$StartProgramsDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
$StartShortcut = Join-Path $StartProgramsDir $ShortcutName
$DesktopDir = [Environment]::GetFolderPath('Desktop')
$DesktopShortcut = Join-Path $DesktopDir $ShortcutName

if ($Uninstall) {
    foreach ($p in @($StartShortcut, $DesktopShortcut)) {
        if (Test-Path -LiteralPath $p -PathType Leaf) {
            Remove-Item -LiteralPath $p -Force
            Write-Output "REMOVED: $p"
        }
    }
    exit 0
}

if (-not (Test-Path -LiteralPath $VbsPath -PathType Leaf)) {
    throw "Launcher non trovato: $VbsPath"
}

$wscriptExe = Join-Path $env:SystemRoot 'System32\wscript.exe'
if (-not (Test-Path -LiteralPath $wscriptExe -PathType Leaf)) { $wscriptExe = 'wscript.exe' }

$antigravityExe = @(
    (Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'),
    (Join-Path $env:ProgramFiles 'Antigravity\Antigravity.exe')
) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1

$iconLoc = if ($antigravityExe) { "$antigravityExe,0" } else { "$wscriptExe,0" }
$wsh = New-Object -ComObject WScript.Shell

function New-ChatShortcut([string]$targetLnk) {
    $parent = Split-Path -Parent $targetLnk
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $sc = $wsh.CreateShortcut($targetLnk)
    $sc.TargetPath = $wscriptExe
    $sc.Arguments = "//B `"$VbsPath`""
    $sc.WorkingDirectory = $ScriptDir
    $sc.WindowStyle = 7
    $sc.Description = 'Allega file o cartelle selezionati nella chat di Antigravity'
    $sc.IconLocation = $iconLoc
    $sc.Save()
}

New-ChatShortcut $StartShortcut
$created = @($StartShortcut)

if ($Desktop) {
    New-ChatShortcut $DesktopShortcut
    $created += $DesktopShortcut
}

[PSCustomObject]@{
    Ok = $true
    Created = $created
    Icon = $iconLoc
    Hint = 'Cerca "Allega in Antigravity" nel Menu Start -> click destro -> Aggiungi alla barra delle applicazioni.'
} | Format-List
