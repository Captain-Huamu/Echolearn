@echo off
chcp 65001 >nul
REM Clear this or Electron starts as plain Node (some terminals set it)
set ELECTRON_RUN_AS_NODE=
REM Prefer project-local tools (node/ffmpeg) over system installs
set PATH=%~dp0tools\node;%~dp0tools\ffmpeg\bin;%PATH%
title EchoLearn
echo ========================================
echo   EchoLearn (portable, no install)
echo ========================================
echo.

cd /d "%~dp0apps\desktop"
if errorlevel 1 (
    echo [ERROR] Cannot find apps\desktop. Run this file inside the echolearn folder.
    pause
    exit /b 1
)

if not exist "dist\index.html" (
    echo [First run] Building frontend, please wait...
    call npm run build
    if errorlevel 1 (
        echo.
        echo [ERROR] Build failed. Check network, or use the dev-mode script instead.
        pause
        exit /b 1
    )
)

echo Starting EchoLearn ... Close the window to stop everything.
echo.
call node_modules\.bin\electron.cmd .
if errorlevel 1 pause
