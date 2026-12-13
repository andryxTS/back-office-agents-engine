@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1"
if errorlevel 1 (
    echo [Computer-Use] Build FAILED.
    exit /b 1
)
echo [Computer-Use] Build completed successfully.
