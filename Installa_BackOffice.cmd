@echo off
setlocal
REM ============================================================================
REM  Installa_BackOffice.cmd — Launcher 1-Clic Installer GUI Back-Office Agents
REM  Avvia installer\setup_wizard.ps1 (HttpListener locale + Microsoft Edge --app)
REM  senza finestre di terminale. Supporta opzionalmente -DryRun / -Port <N>.
REM ============================================================================
set "SCRIPT_DIR=%~dp0"
set "WIZARD_PS1=%SCRIPT_DIR%installer\setup_wizard.ps1"

if not exist "%WIZARD_PS1%" (
    echo [ERRORE] File non trovato: "%WIZARD_PS1%"
    pause
    exit /b 1
)

start "" /b "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%WIZARD_PS1%" %*
endlocal
exit /b 0
