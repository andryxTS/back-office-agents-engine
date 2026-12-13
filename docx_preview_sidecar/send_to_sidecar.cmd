@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0send_to_sidecar.ps1" %*
exit /b %ERRORLEVEL%
