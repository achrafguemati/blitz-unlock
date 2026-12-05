@echo off
title Blitz Unlock Installer
setlocal enabledelayedexpansion

REM Blitz Unlock Installer — Windows (batch)
REM Run from a local clone: install.bat
REM Installs blitz-unlock as a Python package and runs it against your Blitz install.

REM ── Find Python ───────────────────────────────────────────────────────────────
where python3 >nul 2>&1
if %errorlevel% neq 0 (
    where python >nul 2>&1
    if %errorlevel% neq 0 (
        echo Python is not installed or not on PATH.
        echo Install it from https://python.org, then run this script again.
        pause
        exit /b 1
    )
    set PY_CMD=python
) else (
    set PY_CMD=python3
)

REM ── Node.js ───────────────────────────────────────────────────────────────────
where node >nul 2>&1
if %errorlevel% neq 0 (
    echo Node.js is not installed or not on PATH.
    echo Install it from https://nodejs.org, then run this script again.
    pause
    exit /b 1
)

REM ── Install blitz-unlock as a Python package ──────────────────────────────────
echo Installing blitz-unlock Python package...
%PY_CMD% -m pip install --upgrade pip >nul 2>&1
%PY_CMD% -m pip install --user "%~dp0"
if %errorlevel% neq 0 (
    echo Failed to install blitz-unlock.
    pause
    exit /b 1
)

echo.
echo Installed blitz-unlock successfully.

REM ── Add user Scripts to PATH for this session ─────────────────────────────────
for /f "usebackq tokens=*" %%i in (`%PY_CMD% -c "import site; print(site.getusersitepackages())"`) do set "USER_SITE=%%~dpi"
if exist "%USER_SITE%Scripts\blitz.exe" (
    set PATH=%USER_SITE%Scripts;%PATH%
    echo Added %USER_SITE%Scripts to PATH.
) else (
    echo WARNING: Could not find blitz.exe in Python user Scripts directory.
    echo You may need to add it to PATH manually to run 'blitz'.
)

REM ── Run ───────────────────────────────────────────────────────────────────────
echo Running blitz...
blitz
if %errorlevel% neq 0 (
    echo.
    echo Something went wrong. See the error above.
    pause
    exit /b 1
)

echo.
echo Done.
pause
