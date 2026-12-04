@echo off
title Blitz CLI Installer
setlocal enabledelayedexpansion

REM Blitz CLI Installer — Windows (batch)
REM Run from a local clone: install.bat
REM Installs blitz-cli as a Python package and runs it against your Blitz install.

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

where node >nul 2>&1
if %errorlevel% neq 0 (
    echo Node.js is not installed or not on PATH.
    echo Install it from https://nodejs.org, then run this script again.
    pause
    exit /b 1
)

echo Installing blitz-cli Python package...
%PY_CMD% -m pip install --upgrade pip >nul 2>&1
%PY_CMD% -m pip install "%~dp0"
if %errorlevel% neq 0 (
    echo Failed to install blitz-cli.
    pause
    exit /b 1
)

echo Running blitz...
blitz
if %errorlevel% neq 0 (
    echo.
    echo Something went wrong. See the error above.
    pause
    exit /b 1
)

pause
