@echo off
setlocal
REM ============================================================================
REM  Installa_BackOffice.cmd - Launcher 1-Clic Installer GUI Back-Office Agents
REM  Avvia installer\setup_wizard.ps1 con CREATE_NO_WINDOW (zero .vbs, zero
REM  terminale persistente). Supporta opzionalmente -DryRun / -Port <N>.
REM ============================================================================
set "SCRIPT_DIR=%~dp0"
set "WIZARD_PS1=%SCRIPT_DIR%installer\setup_wizard.ps1"

if not exist "%WIZARD_PS1%" (
    echo [ERRORE] File non trovato: "%WIZARD_PS1%"
    pause
    exit /b 1
)

set "BO_WIZARD_PS1=%WIZARD_PS1%"
set "BO_WIZARD_CWD=%SCRIPT_DIR%"
set "BO_WIZARD_ARGS=%*"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$q=[char]34; $psi=New-Object System.Diagnostics.ProcessStartInfo; $psi.FileName=(Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'); $psi.WorkingDirectory=$env:BO_WIZARD_CWD; $psi.UseShellExecute=$false; $psi.CreateNoWindow=$true; $extra=if($env:BO_WIZARD_ARGS){' '+$env:BO_WIZARD_ARGS}else{''}; $psi.Arguments='-NoProfile -ExecutionPolicy Bypass -File '+$q+$env:BO_WIZARD_PS1+$q+$extra; [void][System.Diagnostics.Process]::Start($psi)"
if errorlevel 1 (
    echo [ERRORE] Impossibile avviare l'Installer GUI.
    pause
    exit /b 1
)

endlocal
exit /b 0
