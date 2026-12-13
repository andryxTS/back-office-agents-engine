<#
.SYNOPSIS
    Installa o rimuove la voce di menu contestuale Windows 10 "Aprilo in Antigravity" (HKCU).
.DESCRIPTION
    Registra o elimina in HKCU:\Software\Classes\SystemFileAssociations\<ext>\shell\ApriloInAntigravity
    la voce di menu contestuale per le 11 estensioni supportate dal Sidecar Back-Office (:3016),
    senza richiedere privilegi di amministratore ne Modalita Sviluppatore.
    L'esecuzione passa tramite wscript.exe //B e invoke_win10_silent.vbs per azzerare i lampeggi di console.
.PARAMETER Uninstall
    Rimuove tutte le chiavi ApriloInAntigravity create sotto HKCU:\Software\Classes\SystemFileAssociations.
#>
[CmdletBinding()]
param(
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::InputEncoding  = [System.Text.Encoding]::UTF8
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$ScriptDir    = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$SidecarDir   = Split-Path -Parent $ScriptDir
$RepoRoot     = Split-Path -Parent $SidecarDir
$VbsPath      = Join-Path $ScriptDir 'invoke_win10_silent.vbs'
$ChatVbsPath  = Join-Path $RepoRoot 'ahk_suite\send_to_chat.vbs'
$SidecarPs1   = Join-Path $SidecarDir 'send_to_sidecar.ps1'
$VerbKeyName  = 'ApriloInAntigravity'
$VerbLabel    = 'Aprilo in Antigravity'
$ChatVerbKey  = 'AllegaInChatAntigravity'
$ChatVerbLbl  = 'Allega in chat Antigravity'
$BaseAssocKey = 'HKCU:\Software\Classes\SystemFileAssociations'

$SupportedExtensions = @(
    '.docx',
    '.xlsx',
    '.csv',
    '.pdf',
    '.xml',
    '.p7m',
    '.eml',
    '.ics',
    '.vcf',
    '.sqlite',
    '.db'
)

function Resolve-AntigravityExe {
    $candidates = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'))
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'))
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Antigravity\Antigravity.exe'))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
        $candidates.Add((Join-Path $env:ProgramFiles 'Antigravity\Antigravity.exe'))
    }

    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }

    $cmd = Get-Command -Name 'Antigravity.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $cmd -and -not [string]::IsNullOrWhiteSpace($cmd.Source) -and (Test-Path -LiteralPath $cmd.Source -PathType Leaf)) {
        return $cmd.Source
    }

    return $null
}

function Resolve-WscriptExe {
    if (-not [string]::IsNullOrWhiteSpace($env:SystemRoot)) {
        $candidate = Join-Path $env:SystemRoot 'System32\wscript.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return 'wscript.exe'
}

if ($Uninstall) {
    $results = foreach ($ext in $SupportedExtensions) {
        $verbKey = "$BaseAssocKey\$ext\shell\$VerbKeyName"
        if (Test-Path -LiteralPath $verbKey) {
            Remove-Item -LiteralPath $verbKey -Recurse -Force
            [PSCustomObject]@{
                Extension = $ext
                Action    = 'REMOVED'
                KeyPath   = $verbKey
                Exists    = (Test-Path -LiteralPath $verbKey)
            }
        } else {
            [PSCustomObject]@{
                Extension = $ext
                Action    = 'NOT_FOUND'
                KeyPath   = $verbKey
                Exists    = $false
            }
        }
    }
    foreach ($chatBase in @('HKCU:\Software\Classes\*\shell', 'HKCU:\Software\Classes\Directory\shell')) {
        $ck = "$chatBase\$ChatVerbKey"
        if (Test-Path -LiteralPath $ck) {
            Remove-Item -LiteralPath $ck -Recurse -Force
        }
    }
    $results | Format-Table -AutoSize
    exit 0
}

if (-not (Test-Path -LiteralPath $VbsPath -PathType Leaf)) {
    throw "Launcher VBScript non trovato: $VbsPath"
}
if (-not (Test-Path -LiteralPath $SidecarPs1 -PathType Leaf)) {
    throw "Script target non trovato: $SidecarPs1"
}

$wscriptExe     = Resolve-WscriptExe
$antigravityExe = Resolve-AntigravityExe
$iconValue      = if ($antigravityExe) { "$antigravityExe,0" } else { $null }
$commandValue   = "`"$wscriptExe`" //B `"$VbsPath`" `"%1`""

$installed = foreach ($ext in $SupportedExtensions) {
    $verbKey    = "$BaseAssocKey\$ext\shell\$VerbKeyName"
    $commandKey = "$verbKey\command"

    New-Item -Path $commandKey -Force | Out-Null
    Set-ItemProperty -LiteralPath $verbKey -Name '(Default)' -Value $VerbLabel -Type String
    if ($iconValue) {
        Set-ItemProperty -LiteralPath $verbKey -Name 'Icon' -Value $iconValue -Type String
    } else {
        Remove-ItemProperty -LiteralPath $verbKey -Name 'Icon' -ErrorAction SilentlyContinue
    }
    Set-ItemProperty -LiteralPath $commandKey -Name '(Default)' -Value $commandValue -Type String

    $verbProps = Get-ItemProperty -LiteralPath $verbKey
    $cmdProps  = Get-ItemProperty -LiteralPath $commandKey

    [PSCustomObject]@{
        Extension = $ext
        Exists    = (Test-Path -LiteralPath $verbKey)
        Label     = $verbProps.'(default)'
        Icon      = if ($verbProps.PSObject.Properties['Icon']) { $verbProps.Icon } else { $null }
        Command   = $cmdProps.'(default)'
    }
}

$installed | Format-Table -AutoSize

if (Test-Path -LiteralPath $ChatVbsPath -PathType Leaf) {
    $chatCmd = "`"$wscriptExe`" //B `"$ChatVbsPath`" `"%1`""
    foreach ($chatBase in @('HKCU:\Software\Classes\*\shell', 'HKCU:\Software\Classes\Directory\shell')) {
        $ck = "$chatBase\$ChatVerbKey"
        New-Item -Path "$ck\command" -Force | Out-Null
        Set-ItemProperty -LiteralPath $ck -Name '(Default)' -Value $ChatVerbLbl -Type String
        if ($iconValue) {
            Set-ItemProperty -LiteralPath $ck -Name 'Icon' -Value $iconValue -Type String
        }
        Set-ItemProperty -LiteralPath "$ck\command" -Name '(Default)' -Value $chatCmd -Type String
    }
    Write-Output "Registrato anche '$ChatVerbLbl' su tutti i file (*) e cartelle (Directory)."
}
