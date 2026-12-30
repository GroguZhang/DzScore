@echo off
chcp 65001 >nul
setlocal
title DzScore Setup

echo ==================================================
echo   DzScore One-Click Setup (Windows)
echo ==================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if "%EXIT_CODE%"=="0" (
    echo [DONE] Setup finished. You can now drag an audio file onto transcribe_drop.bat
) else (
    echo [FAILED] Setup exited with code %EXIT_CODE%. Check docs\FAQ.md for common fixes.
)
echo.
pause
exit /b %EXIT_CODE%
