@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title DzScore - Drag ^& Drop Audio to Score

set "REPO_DIR=%~dp0"
set "PY_EXE=%REPO_DIR%.venv\Scripts\python.exe"
set "CLI_PY=%REPO_DIR%scripts\cli.py"

if not exist "%PY_EXE%" (
    echo [ERROR] Virtual environment not found: %PY_EXE%
    echo         Please double-click setup.bat first.
    echo.
    pause
    exit /b 1
)

set "INPUT_FILE=%~1"
if "%INPUT_FILE%"=="" (
    echo Tip: You can drag and drop an .mp3 / .wav / .flac file directly onto transcribe_drop.bat!
    echo.
    set /p "INPUT_FILE=Or paste the full audio file path here: "
)
set "INPUT_FILE=%INPUT_FILE:"=%"

if not exist "%INPUT_FILE%" (
    echo [ERROR] Audio file not found: "%INPUT_FILE%"
    echo.
    pause
    exit /b 1
)

for %%F in ("%INPUT_FILE%") do (
    set "BASE_NAME=%%~nF"
)

echo.
echo Input audio: "%INPUT_FILE%"
echo.
echo Choose a preset profile:
echo   [1] chamber    - Piano / strings duo or solo (Route 1, fastest)
echo   [2] jazz       - Jazz trio / quartet with chords (Route 1)
echo   [3] leadsheet  - Vocal melody + chords + bass (Route 1)
echo   [4] pop        - Dense pop / rock band mix (Route 2, 2-stage stems)
echo.
set "CHOICE=1"
set /p "CHOICE=Enter 1-4 [default 1]: "

set "PROFILE=chamber"
if "%CHOICE%"=="2" set "PROFILE=jazz"
if "%CHOICE%"=="3" set "PROFILE=leadsheet"
if "%CHOICE%"=="4" set "PROFILE=pop"

set "OUT_DIR=%REPO_DIR%output\%BASE_NAME%_%PROFILE%"

echo.
echo Running DzScore (profile=%PROFILE%)...
echo Output folder: "%OUT_DIR%"
echo.

"%PY_EXE%" "%CLI_PY%" ^
  --profile "%PROFILE%" ^
  --input "%INPUT_FILE%" ^
  --output-dir "%OUT_DIR%" ^
  --title "%BASE_NAME%" ^
  --audio-guided-clean ^
  --export-daw-midi ^
  --keep-parts-pdf ^
  --resume

set "EXIT_CODE=%ERRORLEVEL%"
echo.
if "%EXIT_CODE%"=="0" (
    echo [OK] Done! Opening output folder...
    if exist "%OUT_DIR%" start "" "%OUT_DIR%"
) else (
    echo [FAILED] Exit code %EXIT_CODE%. See "%OUT_DIR%\_logs" and docs\FAQ.md.
)
echo.
pause
exit /b %EXIT_CODE%
