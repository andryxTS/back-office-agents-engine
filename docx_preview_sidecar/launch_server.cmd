@echo off
setlocal EnableExtensions
pushd "%~dp0"

set "NODE_EXE="
where node >nul 2>nul
if %ERRORLEVEL%==0 (
    for /f "delims=" %%I in ('where node 2^>nul') do (
        if not defined NODE_EXE if exist "%%~fI" set "NODE_EXE=%%~fI"
    )
)

if not defined NODE_EXE if defined ProgramFiles if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_EXE=%ProgramFiles%\nodejs\node.exe"
if not defined NODE_EXE if defined LOCALAPPDATA if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "NODE_EXE=%LOCALAPPDATA%\Programs\nodejs\node.exe"
if not defined NODE_EXE if defined NVM_SYMLINK if exist "%NVM_SYMLINK%\node.exe" set "NODE_EXE=%NVM_SYMLINK%\node.exe"

if not defined NODE_EXE if defined APPDATA if exist "%APPDATA%\fnm\node-versions" (
    for /f "delims=" %%D in ('dir /b /ad /on "%APPDATA%\fnm\node-versions" 2^>nul') do (
        if exist "%APPDATA%\fnm\node-versions\%%D\installation\node.exe" set "NODE_EXE=%APPDATA%\fnm\node-versions\%%D\installation\node.exe"
    )
)

if not defined NODE_EXE set "NODE_EXE=node.exe"

"%NODE_EXE%" server.mjs
set "EXIT_CODE=%ERRORLEVEL%"
popd
exit /b %EXIT_CODE%
