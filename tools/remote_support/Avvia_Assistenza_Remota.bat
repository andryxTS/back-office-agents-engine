@echo off
if /I "%~1"=="--cli" (
    title Assistenza Remota Back-Office Suite (CLI)
    shift
    node "%~dp0client.mjs" %*
    if errorlevel 1 (
        echo.
        echo Si e' verificato un errore durante l'avvio dell'assistenza remota.
        pause
    )
    exit /b %errorlevel%
)
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0Avvia_Assistenza_Remota.pyw"
    exit /b 0
)
set "BO_RS_DIR=%~dp0"
set "BO_RS_SCRIPT=%~dp0gui_server.mjs"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$q=[char]34; $psi=New-Object System.Diagnostics.ProcessStartInfo; $node=(Join-Path $env:ProgramFiles 'nodejs\node.exe'); if(-not (Test-Path -LiteralPath $node)){ $node=(Join-Path $env:LOCALAPPDATA 'Programs\nodejs\node.exe') }; if(-not (Test-Path -LiteralPath $node)){ $node='node.exe' }; $psi.FileName=$node; $psi.Arguments=$q+$env:BO_RS_SCRIPT+$q; $psi.WorkingDirectory=$env:BO_RS_DIR; $psi.UseShellExecute=$false; $psi.CreateNoWindow=$true; [void][System.Diagnostics.Process]::Start($psi)"
exit /b %errorlevel%
