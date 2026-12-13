<#
.SYNOPSIS
    Installa o rimuove il collegamento Windows "Invia a -> Aprilo in Antigravity".
.DESCRIPTION
    Crea o elimina "%APPDATA%\Microsoft\Windows\SendTo\Aprilo in Antigravity.lnk"
    puntando a powershell.exe con -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden
    e WindowStyle = 7 (minimizzato) per evitare lampeggi di console.
    Pulisce inoltre eventuali residui del vecchio collegamento "Sidecar Antigravity (3016).lnk".
.PARAMETER Uninstall
    Rimuove il collegamento (e l'eventuale collegamento legacy) dalla cartella SendTo di Windows.
#>
[CmdletBinding()]
param(
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

$ScriptDir       = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$TargetScript    = Join-Path $ScriptDir 'send_to_sidecar.ps1'
$SendToDir       = Join-Path $env:APPDATA 'Microsoft\Windows\SendTo'
$ShortcutName    = 'Aprilo in Antigravity.lnk'
$OldShortcutName = 'Sidecar Antigravity (3016).lnk'
$ShortcutPath    = Join-Path $SendToDir $ShortcutName
$OldShortcutPath = Join-Path $SendToDir $OldShortcutName

if ($Uninstall) {
    foreach ($pathToRemove in @($ShortcutPath, $OldShortcutPath)) {
        if (Test-Path -LiteralPath $pathToRemove -PathType Leaf) {
            Remove-Item -LiteralPath $pathToRemove -Force
            Write-Output "REMOVED: $pathToRemove"
        } else {
            Write-Output "NOT_FOUND: $pathToRemove"
        }
    }
    exit 0
}

if (-not (Test-Path -LiteralPath $TargetScript -PathType Leaf)) {
    throw "Script target non trovato: $TargetScript"
}

if (-not (Test-Path -LiteralPath $SendToDir -PathType Container)) {
    New-Item -ItemType Directory -Path $SendToDir -Force | Out-Null
}

$OldShortcutCleaned = $false
if (Test-Path -LiteralPath $OldShortcutPath -PathType Leaf) {
    Remove-Item -LiteralPath $OldShortcutPath -Force
    $OldShortcutCleaned = $true
}

$PowerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path -LiteralPath $PowerShellExe -PathType Leaf)) {
    $PowerShellExe = 'powershell.exe'
}

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath       = $PowerShellExe
$Shortcut.Arguments        = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$TargetScript`""
$Shortcut.WorkingDirectory = $ScriptDir
$Shortcut.WindowStyle      = 7
$Shortcut.Description      = 'Apri il file selezionato nel minibrowser Antigravity (:3016)'
$Shortcut.IconLocation     = "$PowerShellExe,0"
$Shortcut.Save()

# Verifica lettura immediata del collegamento salvato
$Verify = $WshShell.CreateShortcut($ShortcutPath)
[PSCustomObject]@{
    ShortcutPath       = $ShortcutPath
    Exists             = (Test-Path -LiteralPath $ShortcutPath -PathType Leaf)
    OldShortcutCleaned = $OldShortcutCleaned
    OldShortcutExists  = (Test-Path -LiteralPath $OldShortcutPath -PathType Leaf)
    TargetPath         = $Verify.TargetPath
    Arguments          = $Verify.Arguments
    WorkingDirectory   = $Verify.WorkingDirectory
    WindowStyle        = $Verify.WindowStyle
} | Format-List
