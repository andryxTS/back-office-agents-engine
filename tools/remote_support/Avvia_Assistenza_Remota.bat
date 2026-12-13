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
wscript.exe //B //NoLogo "%~dp0Avvia_Assistenza_Remota.vbs"
