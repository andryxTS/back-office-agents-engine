<#
.SYNOPSIS
    Scarica i pacchetti installer Windows x64 ufficiali in installer\packages\ per installazioni offline veloci da chiavetta USB.
.PARAMETER TargetDir
    Cartella di destinazione (default: installer\packages\ accanto allo script).
.PARAMETER Force
    Riscarica i pacchetti anche se gia' presenti.
#>
[CmdletBinding()]
param(
    [string]$TargetDir = '',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

$ScriptDir = if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
if ([string]::IsNullOrWhiteSpace($TargetDir)) {
    $TargetDir = Join-Path $ScriptDir 'packages'
}
New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null

$winget = Get-Command winget.exe -ErrorAction SilentlyContinue
if (-not $winget) {
    throw 'winget.exe non trovato su questo PC.'
}

$packages = @(
    @{ Key = 'git';    Id = 'Git.Git';               Label = 'Git for Windows x64' },
    @{ Key = 'python'; Id = 'Python.Python.3.12';    Label = 'Python 3.12 x64' },
    @{ Key = 'node';   Id = 'OpenJS.NodeJS.LTS';     Label = 'Node.js LTS x64' },
    @{ Key = 'ahk';    Id = 'AutoHotkey.AutoHotkey'; Label = 'AutoHotkey v2' },
    @{ Key = 'chrome'; Id = 'Google.Chrome';         Label = 'Google Chrome x64' },
    @{ Key = 'gdrive'; Id = 'Google.GoogleDrive';    Label = 'Google Drive for Desktop' }
)

foreach ($pkg in $packages) {
    $sub = Join-Path $TargetDir $pkg.Key
    New-Item -ItemType Directory -Path $sub -Force | Out-Null
    $existing = @(Get-ChildItem -LiteralPath $sub -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in @('.exe', '.msi') })
    if ($existing.Count -gt 0 -and -not $Force) {
        Write-Host "[SKIP] $($pkg.Label): gia' presente ($($existing[0].Name))" -ForegroundColor Green
        continue
    }
    Write-Host "[DOWNLOAD] $($pkg.Label) ($($pkg.Id))..." -ForegroundColor Cyan
    & winget download --id $pkg.Id -e --source winget --architecture x64 --accept-package-agreements --accept-source-agreements --download-directory $sub
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Download fallito per $($pkg.Id) (exit $LASTEXITCODE). L'installer usera' winget online come fallback."
    }
}

# Antigravity 2.0 (controlla Downloads o avvisa)
$agyDir = Join-Path $TargetDir 'antigravity'
New-Item -ItemType Directory -Path $agyDir -Force | Out-Null
$agyExisting = @(Get-ChildItem -LiteralPath $agyDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in @('.exe', '.msi') })
if ($agyExisting.Count -gt 0 -and -not $Force) {
    Write-Host "[OK] Antigravity 2.0 gia' presente: $($agyExisting[0].Name)" -ForegroundColor Green
} else {
    $dlDir = Join-Path $env:USERPROFILE 'Downloads'
    $foundDl = if (Test-Path -LiteralPath $dlDir) {
        Get-ChildItem -LiteralPath $dlDir -File -Filter '*Antigravity*.exe' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    } else { $null }
    if ($null -ne $foundDl) {
        Copy-Item -LiteralPath $foundDl.FullName -Destination (Join-Path $agyDir $foundDl.Name) -Force
        Write-Host "[COPIATO] Antigravity 2.0 trovato in Downloads e copiato in $agyDir\$($foundDl.Name)" -ForegroundColor Green
    } else {
        Write-Host "[NOTA] Per includere anche Antigravity 2.0 offline, scarica l'installer da https://antigravity.google/download e copialo in: $agyDir" -ForegroundColor Yellow
    }
}

# Node.js portabile (per Assistenza Remota Bootstrap pre-install zero-dipendenze, firmato OpenJS)
$portableNodeDir = Join-Path $TargetDir 'node_portable'
New-Item -ItemType Directory -Path $portableNodeDir -Force | Out-Null
$portableNodeExe = Join-Path $portableNodeDir 'node.exe'
if ((Test-Path -LiteralPath $portableNodeExe -PathType Leaf) -and -not $Force) {
    Write-Host "[SKIP] Node.js portabile: gia' presente ($portableNodeExe)" -ForegroundColor Green
} else {
    $sysNode = Get-Command node.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $sysNode -and $sysNode.Source -and (Test-Path -LiteralPath $sysNode.Source -PathType Leaf)) {
        Copy-Item -LiteralPath $sysNode.Source -Destination $portableNodeExe -Force
        Write-Host "[COPIATO] Node.js portabile copiato in: $portableNodeExe" -ForegroundColor Green
    } else {
        Write-Warning "node.exe non trovato su questo PC: copialo manualmente in $portableNodeExe per l'Assistenza Remota Bootstrap."
    }
}

Write-Host "`nCompletato! Cache offline pronta in: $TargetDir" -ForegroundColor Cyan
exit 0
