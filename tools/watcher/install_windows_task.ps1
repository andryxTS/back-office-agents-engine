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

$VbsPath = Join-Path $PSScriptRoot "launch_watcher_hidden.vbs"
if (-not (Test-Path $VbsPath)) {
    throw "File mancante: $VbsPath"
}

$Action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B //NoLogo `"$VbsPath`""
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 365)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Back-Office Watcher Modulare con Tray Badge e Notifiche Windows" -Force | Out-Null
Write-Host "Task '$TaskName' installato (avvio al logon, 0 finestre). Per avviare subito: schtasks /run /tn `"$TaskName`""
