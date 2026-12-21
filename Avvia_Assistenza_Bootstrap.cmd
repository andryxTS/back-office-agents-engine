@echo off
setlocal
REM ============================================================================
REM  Avvia_Assistenza_Bootstrap.cmd - Launcher 1-Clic Assistenza Remota Pre-Install
REM  Avvia installer\bootstrap_remote_support.mjs con node.exe portabile firmato
REM  OpenJS (installer\packages\node_portable\node.exe) o fallback node di sistema.
REM  Zero .vbs, zero dipendenze npm, zero falsi positivi AMSI.
REM ============================================================================
set "SCRIPT_DIR=%~dp0"
set "BOOTSTRAP_MJS=%SCRIPT_DIR%installer\bootstrap_remote_support.mjs"
set "PORTABLE_NODE=%SCRIPT_DIR%installer\packages\node_portable\node.exe"
set "NODE_EXE="

if not exist "%BOOTSTRAP_MJS%" (
    echo [ERRORE] File non trovato: "%BOOTSTRAP_MJS%"
    pause
    exit /b 1
)

if exist "%PORTABLE_NODE%" (
    set "NODE_EXE=%PORTABLE_NODE%"
) else (
    for /f "delims=" %%N in ('where node.exe 2^>nul') do (
        if not defined NODE_EXE set "NODE_EXE=%%N"
    )
)
if not defined NODE_EXE (
    if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_EXE=%ProgramFiles%\nodejs\node.exe"
)
if not defined NODE_EXE (
    echo [ERRORE] node.exe non trovato.
    echo Copia node.exe portabile in: "%PORTABLE_NODE%"
    echo oppure installa Node.js LTS prima di avviare l'assistenza remota.
    pause
    exit /b 1
)

set "BO_BS_NODE=%NODE_EXE%"
set "BO_BS_MJS=%BOOTSTRAP_MJS%"
set "BO_BS_CWD=%SCRIPT_DIR%"
set "BO_BS_ARGS=%*"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$q=[char]34; $psi=New-Object System.Diagnostics.ProcessStartInfo; $psi.FileName=$env:BO_BS_NODE; $psi.WorkingDirectory=$env:BO_BS_CWD; $psi.UseShellExecute=$false; $psi.CreateNoWindow=$true; $extra=if($env:BO_BS_ARGS){' '+$env:BO_BS_ARGS}else{' --auto-start --mode full'}; $psi.Arguments=$q+$env:BO_BS_MJS+$q+$extra; [void][System.Diagnostics.Process]::Start($psi)"
if errorlevel 1 (
    echo [ERRORE] Impossibile avviare Assistenza Remota Bootstrap.
    pause
    exit /b 1
)

endlocal
exit /b 0
