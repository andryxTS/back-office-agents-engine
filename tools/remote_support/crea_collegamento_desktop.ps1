[CmdletBinding()]
param(
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VbsPath = Join-Path $ScriptDir 'Avvia_Assistenza_Remota.vbs'
$DesktopDir = [Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $DesktopDir 'Assistenza Remota Back-Office.lnk'

if (-not (Test-Path -LiteralPath $VbsPath -PathType Leaf)) {
    $msg = "File launcher non trovato: $VbsPath"
    if ($Json) {
        @{ ok = $false; error = $msg } | ConvertTo-Json -Compress
    } else {
        Write-Error $msg
    }
    exit 1
}

try {
    $wsh = New-Object -ComObject WScript.Shell
    $sc = $wsh.CreateShortcut($ShortcutPath)
    $sc.TargetPath = "$env:SystemRoot\System32\wscript.exe"
    $sc.Arguments = "//B //NoLogo `"$VbsPath`""
    $sc.WorkingDirectory = $ScriptDir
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
