<#
.SYNOPSIS
    Installer Windows per Antigravity Back-Office Keep-Alive (orientato a macchine clienti PMI).
.DESCRIPTION
    Verifica i prerequisiti (Python 3.10+, pywinpty, agy CLI, AutoHotkey v2),
    crea ~/.gemini/keepalive_config.json, registra l'avvio automatico At Logon
    tramite Task Scheduler (con fallback in shell:startup) ed esegue uno smoke test --dry-run.
#>

[CmdletBinding()]
param(
    [string]$Project = "Back-Office Remoto",
    [string]$AgyBin = "agy",
    [switch]$SkipTask,
    [switch]$ForceConfig
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$WindowsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$KeepAliveDir = Split-Path -Parent $WindowsDir
$KeepAlivePy = Join-Path $KeepAliveDir "agy_keepalive.py"
$AhkScript = Join-Path $WindowsDir "antigravity_keepalive.ahk"

function Write-Step([string]$Msg) {
    Write-Host "`n==> $Msg" -ForegroundColor Cyan
}

function Write-Ok([string]$Msg) {
    Write-Host "  [OK] $Msg" -ForegroundColor Green
}

function Write-Warn([string]$Msg) {
    Write-Host "  [ATTENZIONE] $Msg" -ForegroundColor Yellow
}

function Write-Fail([string]$Msg) {
    Write-Host "  [ERRORE] $Msg" -ForegroundColor Red
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Installazione Antigravity Back-Office Keep-Alive (Windows)" -ForegroundColor Cyan
Write-Host "  Progetto remoto: $Project" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

# 1. Verifica Python 3.10+
Write-Step "1/5 Verifica Python 3.10+"
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    Write-Fail "Python non trovato nel PATH."
    Write-Host "  Remediation: installa Python 3.10+ con:" -ForegroundColor Yellow
    Write-Host "    winget install Python.Python.3.12" -ForegroundColor White
    Write-Host "  oppure da https://www.python.org/downloads/ (spunta 'Add python.exe to PATH')." -ForegroundColor White
    exit 1
}

$pyVersionRaw = (& python --version 2>&1).ToString().Trim()
if ($pyVersionRaw -match "Python\s+(\d+)\.(\d+)") {
    $pyMajor = [int]$Matches[1]
    $pyMinor = [int]$Matches[2]
    if ($pyMajor -lt 3 -or ($pyMajor -eq 3 -and $pyMinor -lt 10)) {
        Write-Fail "Versione Python rilevata troppo vecchia: $pyVersionRaw (richiesto >= 3.10)."
        Write-Host "  Remediation: aggiorna Python tramite 'winget install Python.Python.3.12'." -ForegroundColor Yellow
        exit 1
    }
    Write-Ok "$pyVersionRaw ($($pythonCmd.Source))"
} else {
    Write-Warn "Impossibile determinare la versione di Python ($pyVersionRaw). Continuo comunque."
}

# 2. Verifica / installazione pywinpty
Write-Step "2/5 Verifica modulo Python 'pywinpty'"
$hasPywinpty = $false
try {
    & python -c "import winpty" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $hasPywinpty = $true
    }
} catch {
    $hasPywinpty = $false
}

if ($hasPywinpty) {
    Write-Ok "Modulo 'pywinpty' già installato."
} else {
    Write-Warn "Modulo 'pywinpty' non presente. Installazione automatica in corso..."
    & python -m pip install --upgrade pywinpty
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "Installazione di 'pywinpty' fallita."
        Write-Host "  Remediation: esegui manualmente 'python -m pip install --upgrade pywinpty'." -ForegroundColor Yellow
        exit 1
    }
    Write-Ok "Modulo 'pywinpty' installato correttamente."
}

# 3. Verifica agy CLI
Write-Step "3/5 Verifica Antigravity CLI ('$AgyBin')"
$agyCmd = Get-Command $AgyBin -ErrorAction SilentlyContinue
if ($agyCmd) {
    Write-Ok "CLI trovata: $($agyCmd.Source)"
} else {
    Write-Warn "Comando '$AgyBin' non trovato nel PATH."
    Write-Host "  Remediation per il tecnico/installatore:" -ForegroundColor Yellow
    Write-Host "    1) Installa Antigravity Desktop / CLI sul PC cliente." -ForegroundColor White
    Write-Host "    2) Verifica che la cartella contenente 'agy' sia nel PATH utente." -ForegroundColor White
    Write-Host "    3) Se 'agy' è in un percorso personalizzato, riesegui con -AgyBin 'C:\percorso\agy.cmd'." -ForegroundColor White
}

# 4. Verifica AutoHotkey v2
Write-Step "4/5 Verifica AutoHotkey v2"
$ahkExe = $null
$ahkCandidates = @(
    "C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe",
    "C:\Program Files\AutoHotkey\v2\AutoHotkey.exe",
    (Join-Path $env:LOCALAPPDATA "Programs\AutoHotkey\v2\AutoHotkey64.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\AutoHotkey\v2\AutoHotkey.exe")
)
foreach ($candidate in $ahkCandidates) {
    if (Test-Path $candidate) {
        $ahkExe = $candidate
        break
    }
}
if (-not $ahkExe) {
    $ahkInPath = Get-Command AutoHotkey64.exe -ErrorAction SilentlyContinue
    if ($ahkInPath) {
        $ahkExe = $ahkInPath.Source
    }
}

if ($ahkExe) {
    Write-Ok "AutoHotkey v2 trovato: $ahkExe"
} else {
    Write-Warn "AutoHotkey v2 non trovato."
    Write-Host "  Remediation:" -ForegroundColor Yellow
    Write-Host "    winget install AutoHotkey.AutoHotkey" -ForegroundColor White
    Write-Host "  oppure scarica AutoHotkey v2 da: https://www.autohotkey.com/" -ForegroundColor White
}

# 5. Configurazione ~/.gemini/keepalive_config.json
Write-Step "5/5 Configurazione, avvio automatico e smoke test"
$geminiDir = Join-Path $env:USERPROFILE ".gemini"
$logsDir = Join-Path $geminiDir "logs"
$configPath = Join-Path $geminiDir "keepalive_config.json"

if (-not (Test-Path $geminiDir)) {
    New-Item -ItemType Directory -Path $geminiDir -Force | Out-Null
}
if (-not (Test-Path $logsDir)) {
    New-Item -ItemType Directory -Path $logsDir -Force | Out-Null
}

if ((Test-Path $configPath) -and (-not $ForceConfig)) {
    Write-Ok "Configurazione già esistente mantenuta: $configPath (usa -ForceConfig per sovrascrivere)."
} else {
    $cfgObj = [ordered]@{
        enabled                    = $true
        project                    = $Project
        model                      = "gemini-4-hydrogen-low"
        agy_bin                    = $AgyBin
        wait_seconds               = 25
        start_day_wait_seconds     = 45
        exit_wait_seconds          = 6
        fast_wait_seconds          = 12
        fast_exit_wait_seconds     = 2
        coverage_hours             = 6
        adaptive_schedule          = $true
        morning_interval_minutes   = 180
        afternoon_interval_minutes = 90
        evening_interval_minutes   = 60
        eod_min_gap_minutes        = 25
        log_file                   = "~/.gemini/logs/agy_keepalive.log"
    }
    $jsonContent = $cfgObj | ConvertTo-Json -Depth 4
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($configPath, $jsonContent + "`n", $utf8NoBom)
    Write-Ok "Configurazione salvata in: $configPath"
}

# Registrazione Task Scheduler At Logon (o fallback shell:startup)
if ($SkipTask) {
    Write-Warn "Registrazione avvio automatico saltata (-SkipTask)."
} elseif (-not $ahkExe) {
    Write-Warn "Impossibile registrare l'avvio automatico finché AutoHotkey v2 non è installato."
} else {
    $taskName = "AntigravityKeepAlive"
    $taskRegistered = $false
    try {
        $action = New-ScheduledTaskAction -Execute $ahkExe -Argument "`"$AhkScript`""
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
        $settings = New-ScheduledTaskSettingsSet `
            -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries `
            -StartWhenAvailable `
            -MultipleInstances IgnoreNew
        Register-ScheduledTask `
            -TaskName $taskName `
            -Action $action `
            -Trigger $trigger `
            -Settings $settings `
            -Description "Mantiene attiva la sessione remota Antigravity Back-Office (cadenza adattiva 180/90/60m, hook shutdown/lock/resume)." `
            -Force | Out-Null
        $taskRegistered = $true
        Write-Ok "Attività pianificata '$taskName' registrata in Task Scheduler (At Logon)."
    } catch {
        Write-Warn "Task Scheduler non disponibile senza privilegi ($($_.Exception.Message)). Uso fallback shell:startup..."
    }

    if (-not $taskRegistered) {
        try {
            $startupDir = [Environment]::GetFolderPath("Startup")
            $lnkPath = Join-Path $startupDir "AntigravityKeepAlive.lnk"
            $wsh = New-Object -ComObject WScript.Shell
            $shortcut = $wsh.CreateShortcut($lnkPath)
            $shortcut.TargetPath = $ahkExe
            $shortcut.Arguments = "`"$AhkScript`""
            $shortcut.WorkingDirectory = $WindowsDir
            $shortcut.Description = "Antigravity Back-Office Keep-Alive"
            $shortcut.Save()
            Write-Ok "Collegamento di avvio automatico creato in: $lnkPath"
        } catch {
            Write-Fail "Impossibile creare il collegamento in shell:startup: $($_.Exception.Message)"
        }
    }
}

# Smoke test --dry-run
Write-Host ""
Write-Host "  Esecuzione smoke test (--dry-run)..." -ForegroundColor Cyan
$smokeOutput = & python $KeepAlivePy ping --dry-run
if ($LASTEXITCODE -eq 0) {
    Write-Ok "Smoke test superato:"
    Write-Host "  $smokeOutput" -ForegroundColor Gray
} else {
    Write-Fail "Smoke test fallito (exit code $LASTEXITCODE)."
}

# Box finale Promemoria Primo Login Una-Tantum
Write-Host ""
Write-Host "=================================================================" -ForegroundColor Yellow
Write-Host "  PROMEMORIA PRIMO LOGIN UNA-TANTUM (OBBLIGATORIO)" -ForegroundColor Yellow
Write-Host "=================================================================" -ForegroundColor Yellow
Write-Host "  Prima di lasciare attivo il servizio sul PC del cliente," -ForegroundColor White
Write-Host "  esegui UNA SOLA VOLTA il login dell'account Google in PowerShell:" -ForegroundColor White
Write-Host ""
Write-Host "    $AgyBin login" -ForegroundColor Green
Write-Host ""
Write-Host "  Oppure verifica subito il collegamento al progetto remoto:" -ForegroundColor White
Write-Host "    $AgyBin --remote-agent --project `"$Project`"" -ForegroundColor Green
Write-Host ""
Write-Host "  Se in futuro la sessione dovesse scadere (Exit Code 10)," -ForegroundColor White
Write-Host "  apparirà una notifica Windows per ripetere '$AgyBin login'." -ForegroundColor White
Write-Host "=================================================================" -ForegroundColor Yellow
