<#
.SYNOPSIS
    Installa o rimuove la voce di menu contestuale Windows 10 "Aprilo in Antigravity" (HKCU).
.DESCRIPTION
    Registra o elimina in HKCU:\Software\Classes\SystemFileAssociations\<ext>\shell\ApriloInAntigravity
    la voce di menu contestuale per le 11 estensioni supportate dal Sidecar Back-Office (:3016),
    senza richiedere privilegi di amministratore ne Modalita Sviluppatore.
    L'esecuzione passa tramite pythonw.exe e invoke_win10_silent.pyw (zero-VBS) per azzerare i lampeggi di console.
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
$PywPath      = Join-Path $ScriptDir 'invoke_win10_silent.pyw'
$ChatPywPath  = Join-Path $RepoRoot 'ahk_suite\send_to_chat.pyw'
$ChatPyPath   = Join-Path $RepoRoot 'tools\inject_chat_path.py'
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

function Resolve-PowerShellExe {
    if (-not [string]::IsNullOrWhiteSpace($env:SystemRoot)) {
        $candidate = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return 'powershell.exe'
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

if (-not (Test-Path -LiteralPath $PywPath -PathType Leaf)) {
    throw "Launcher zero-VBS non trovato: $PywPath"
}
if (-not (Test-Path -LiteralPath $SidecarPs1 -PathType Leaf)) {
    throw "Script target non trovato: $SidecarPs1"
}

$pythonwExe     = Resolve-PythonwExe
$psExe          = Resolve-PowerShellExe
$antigravityExe = Resolve-AntigravityExe
$iconValue      = if ($antigravityExe) { "$antigravityExe,0" } else { $null }
$commandValue   = if ($pythonwExe) {
    "`"$pythonwExe`" `"$PywPath`" `"%1`""
} else {
    "`"$psExe`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$SidecarPs1`" -FilePath `"%1`""
}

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

if ((Test-Path -LiteralPath $ChatPywPath -PathType Leaf) -and $pythonwExe) {
    $chatCmd = "`"$pythonwExe`" `"$ChatPywPath`" `"%1`""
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
} elseif (Test-Path -LiteralPath $ChatPyPath -PathType Leaf) {
    $chatCmd = "`"$psExe`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"& python `'$ChatPyPath`' --autostart `'%1`'`""
    foreach ($chatBase in @('HKCU:\Software\Classes\*\shell', 'HKCU:\Software\Classes\Directory\shell')) {
        $ck = "$chatBase\$ChatVerbKey"
        New-Item -Path "$ck\command" -Force | Out-Null
        Set-ItemProperty -LiteralPath $ck -Name '(Default)' -Value $ChatVerbLbl -Type String
        if ($iconValue) {
            Set-ItemProperty -LiteralPath $ck -Name 'Icon' -Value $iconValue -Type String
        }
        Set-ItemProperty -LiteralPath "$ck\command" -Name '(Default)' -Value $chatCmd -Type String
    }
    Write-Output "Registrato anche '$ChatVerbLbl' (fallback PowerShell) su tutti i file (*) e cartelle (Directory)."
}
