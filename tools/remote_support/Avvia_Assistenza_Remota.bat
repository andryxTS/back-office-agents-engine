@echo off
title Assistenza Remota Back-Office Suite
node "%~dp0client.mjs"
if errorlevel 1 (
    echo.
    echo Si e' verificato un errore durante l'avvio dell'assistenza remota.
    pause
)
