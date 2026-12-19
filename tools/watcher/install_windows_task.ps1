param(
    [switch]$Uninstall,
    [switch]$ForceLegacy
)

$ErrorActionPreference = "Stop"
$TaskName = "AntigravityBackOfficeWatcher"

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Task '$TaskName' rimosso."
    } else {
        Write-Host "Task '$TaskName' non presente."
    }
    exit 0
}

$EngineRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$SidecarManifest = Join-Path $EngineRoot ".agents\plugins\backoffice-suite\sidecars\backoffice_watcher\sidecar.json"
$TrayAutostartLnk = Join-Path ([Environment]::GetFolderPath("Startup")) "AntigravityTrayAutostart.lnk"
if (-not $ForceLegacy -and ((Test-Path $SidecarManifest) -or (Test-Path $TrayAutostartLnk))) {
    Write-Warning "Il Back-Office Watcher gira gia' nativamente come sidecar del plugin Antigravity 'backoffice-suite' (evitare doppie istanze). Usa tools/watcher/install_antigravity_autostart.ps1, oppure passa -ForceLegacy per forzare il vecchio Scheduled Task --tray."
    exit 0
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
    return 'pythonw.exe'
}

$WatcherScript = Join-Path $PSScriptRoot "backoffice_watcher.py"
if (-not (Test-Path $WatcherScript)) {
    throw "File mancante: $WatcherScript"
}

$PythonwExe = Resolve-PythonwExe
$Action = New-ScheduledTaskAction -Execute $PythonwExe -Argument "`"$WatcherScript`" run --tray" -WorkingDirectory $EngineRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 365)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Back-Office Watcher Modulare con Tray Badge e Notifiche Windows" -Force | Out-Null
Write-Host "Task '$TaskName' installato (avvio al logon via pythonw.exe, 0 finestre). Per avviare subito: Start-ScheduledTask -TaskName `"$TaskName`""
