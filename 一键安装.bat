@echo off
rem EchoLearn one-click setup - choose download source (ASCII only: cmd reads this file as GBK)
setlocal
set "ROOT=%~dp0"

echo ============================================
echo    EchoLearn One-Click Setup
echo ============================================
echo.
echo  Select download source:
echo.
echo    1. Official sources
echo       (python.org / nodejs.org / gyan.dev / PyPI / npm)
echo       Recommended with fast international network.
echo.
echo    2. Mirror sources - public CDN
echo       (Huawei Cloud / npmmirror / Aliyun)
echo       Fast in mainland China. Same files, mirrored.
echo.
echo  Close this window to cancel - nothing will be installed.
echo.
choice /c 12 /n /m "Your choice (1 or 2): "
if errorlevel 2 goto mirror
if errorlevel 1 goto official
goto end

:official
echo.
echo Using OFFICIAL sources ...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\setup.ps1" -Source official
goto end

:mirror
echo.
echo Using MIRROR sources ...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\setup.ps1" -Source mirror
goto end

:end
echo.
echo Setup finished. You can close this window.
pause
