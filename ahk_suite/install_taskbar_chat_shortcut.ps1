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
$PywPath = Join-Path $ScriptDir 'send_to_chat.pyw'
$ShortcutName = 'Allega in Antigravity.lnk'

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

if (-not (Test-Path -LiteralPath $PywPath -PathType Leaf)) {
    throw "Launcher non trovato: $PywPath"
}

$pythonwExe = Resolve-PythonwExe
if (-not $pythonwExe) {
    throw "pythonw.exe non trovato nel sistema."
}

$antigravityExe = @(
    (Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'),
    (Join-Path $env:ProgramFiles 'Antigravity\Antigravity.exe')
) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1

$iconLoc = if ($antigravityExe) { "$antigravityExe,0" } else { "$pythonwExe,0" }
$wsh = New-Object -ComObject WScript.Shell

function New-ChatShortcut([string]$targetLnk) {
    $parent = Split-Path -Parent $targetLnk
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $sc = $wsh.CreateShortcut($targetLnk)
    $sc.TargetPath = $pythonwExe
    $sc.Arguments = "`"$PywPath`""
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
