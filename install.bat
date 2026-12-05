@echo off
setlocal EnableExtensions
title Blitz Unlock - automatic setup

REM Blitz Unlock - one-click Windows installer and updater.
REM
REM Double-click this file, or run it from a terminal:
REM   install.bat
REM   install.bat --dry-run
REM
REM It installs Python and Node.js when they are missing, installs the
REM blitz-unlock package, and runs the safe Blitz upgrade (install first,
REM then patch). The upgrade verifies that Blitz starts and rolls back
REM automatically when it does not.

set "REPO=achrafguemati/blitz-unlock"
set "SOURCE_ZIP=https://github.com/%REPO%/archive/refs/heads/main.zip"
set "WHEEL_ZIP=https://github.com/%REPO%/releases/latest/download/blitz-unlock-wheel.zip"
set "SUMS_URL=https://github.com/%REPO%/releases/latest/download/SHA256SUMS.txt"
set "CONFIG=%USERPROFILE%\.config\blitz-unlock\config.yaml"
set "WORK=%TEMP%\blitz-unlock-setup"
set "PYTHON="
set "SRC="
set "WHEEL="
set "DRY_RUN="
set "VERBOSE="
set "NO_PAUSE="
set "CHECKSUM_FAILED="
set "RC=0"

if /I not "%OS%"=="Windows_NT" (
    echo This installer is for Windows only.
    set "RC=1"
    goto :Finish
)

:ParseArgs
if "%~1"=="" goto :ArgsDone
if /I "%~1"=="--help" goto :Usage
if /I "%~1"=="/?" goto :Usage
if /I "%~1"=="--dry-run" (
    set "DRY_RUN=--dry-run"
    shift
    goto :ParseArgs
)
if /I "%~1"=="--verbose" (
    set "VERBOSE=--verbose"
    shift
    goto :ParseArgs
)
if /I "%~1"=="--yes" (
    set "NO_PAUSE=1"
    shift
    goto :ParseArgs
)
if /I "%~1"=="-y" (
    set "NO_PAUSE=1"
    shift
    goto :ParseArgs
)
echo Unknown option: %~1
set "RC=1"
echo.
goto :Usage

:ArgsDone
echo ============================================================
echo   Blitz Unlock - automatic installer
echo ============================================================
echo.
if defined DRY_RUN echo Dry run: no Blitz files will be changed.
echo.

REM --- Python ---
call :FindPython
if defined PYTHON goto :PythonReady

echo Python 3.10+ was not found. Trying to install Python 3.12 with winget...
call :InstallPython
call :RefreshPath
call :FindPython
if defined PYTHON goto :PythonReady

echo.
echo [X] Python 3.10+ is required.
echo     Install it from https://www.python.org/downloads/windows/
echo     then run this file again.
start "" "https://www.python.org/downloads/windows/"
set "RC=1"
goto :Finish

:PythonReady
echo [OK] Python found.
"%PYTHON%" --version

REM --- Node.js ---
call :FindNode
if defined NODE_OK goto :NodeReady

echo Node.js 18+ was not found. Trying to install Node.js LTS with winget...
call :InstallNode
call :RefreshPath
call :FindNode
if defined NODE_OK goto :NodeReady

echo.
echo [X] Node.js 18+ is required to repack Blitz's app.asar.
echo     Install it from https://nodejs.org/en/download
echo     then run this file again.
start "" "https://nodejs.org/en/download"
set "RC=1"
goto :Finish

:NodeReady
echo [OK] Node.js found.

REM --- Get the package ---
if not exist "%~dp0src\blitz_cli\cli.py" goto :CheckBundledWheel
if not exist "%~dp0src\blitz_cli\patches\pro-subscriber.json" goto :CheckBundledWheel
if exist "%~dp0pyproject.toml" goto :InstallLocal

:CheckBundledWheel
if exist "%~dp0blitz_unlock-*.whl" goto :InstallBundledWheel

call :DownloadReleaseWheel
if defined CHECKSUM_FAILED goto :ChecksumFailed
if not errorlevel 1 goto :InstallWheel

echo The release bundle was not available; using the latest source instead.
call :DownloadSource
if errorlevel 1 goto :DownloadFailed
goto :InstallSource

:InstallLocal
set "SRC=%~dp0."
goto :InstallSource

:InstallBundledWheel
for /f "delims=" %%W in ('dir /b /a-d "%~dp0blitz_unlock-*.whl" 2^>nul') do set "WHEEL=%~dp0%%W"
if not defined WHEEL goto :DownloadRelease
goto :InstallWheel

:DownloadRelease
call :DownloadReleaseWheel
if defined CHECKSUM_FAILED goto :ChecksumFailed
if errorlevel 1 goto :DownloadFailed
goto :InstallWheel

:InstallWheel
echo.
echo Installing blitz-unlock...
call :EnsurePip
if errorlevel 1 goto :PipFailed
"%PYTHON%" -m pip install --user --upgrade --no-warn-script-location "%WHEEL%"
if errorlevel 1 goto :PipFailed
"%PYTHON%" -c "import blitz_cli" >nul 2>&1
if errorlevel 1 goto :PipFailed
goto :Installed

:InstallSource
echo.
echo Installing blitz-unlock from source...
call :EnsurePip
if errorlevel 1 goto :PipFailed
"%PYTHON%" -m pip install --user --upgrade --no-warn-script-location "%SRC%"
if errorlevel 1 goto :PipFailed
"%PYTHON%" -c "import blitz_cli" >nul 2>&1
if errorlevel 1 goto :PipFailed
goto :Installed

:Installed
REM --- Recommended configuration ---
if defined DRY_RUN goto :RunUpgrade
call :WriteConfig
if errorlevel 1 goto :ConfigFailed

REM --- Safe Blitz upgrade ---
:RunUpgrade
echo.
echo ============================================================
echo   Updating Blitz and applying patches
echo ============================================================
echo Blitz will be closed during the update.
echo.
if exist "%CONFIG%" (
    "%PYTHON%" -m blitz_cli --config "%CONFIG%" upgrade %DRY_RUN% %VERBOSE%
) else (
    "%PYTHON%" -m blitz_cli upgrade %DRY_RUN% %VERBOSE%
)
if errorlevel 1 goto :UpgradeFailed
if defined DRY_RUN goto :DryRunDone

echo.
"%PYTHON%" -m blitz_cli status
goto :Success

:DryRunDone
echo.
echo [OK] Dry run complete. No Blitz files were changed.
set "RC=0"
goto :Finish

:UpgradeFailed
echo.
echo [X] The Blitz update could not be completed.
echo     Your previous files were kept or restored.
echo     Try again, or run: python -m blitz_cli doctor
set "RC=1"
goto :Finish

:Success
echo.
echo ============================================================
echo   Done
echo ============================================================
echo Blitz is installed and ready.
echo If patches were applied, the build was launched and checked.
echo.
echo If this Blitz build is newer than the patches support, it was
echo installed and left unpatched so it still works. Run this
echo installer again after a patch update.
echo.
echo Useful commands:
echo   python -m blitz_cli status
echo   python -m blitz_cli patch
echo   python -m blitz_cli rollback
echo.
echo If your Python Scripts folder is on PATH, you can use blitz instead.
set "RC=0"
goto :Finish

:Usage
echo.
echo Usage: install.bat [--dry-run] [--verbose] [--yes]
echo.
echo   --dry-run   Show what would happen without changing Blitz.
echo   --verbose   Show detailed CLI logging.
echo   --yes       Do not pause at the end (for scripts).
echo.
echo The installer sets up Python and Node.js if needed, installs the
echo latest blitz-unlock release, updates Blitz, applies the recommended
echo patches, and verifies that Blitz starts. The release download is
echo checked against the published SHA-256 checksums. If patching breaks
echo Blitz, it rolls back to the pristine files.
goto :Finish

:DownloadFailed
echo.
echo [X] Could not download blitz-unlock.
echo     Check your internet connection and try again.
set "RC=1"
goto :Finish

:PipFailed
echo.
echo [X] Could not install blitz-unlock with pip.
echo     Check the messages above, then try again.
set "RC=1"
goto :Finish

:ChecksumFailed
echo.
echo [X] The downloaded release did not match its published SHA-256 checksum.
echo     For your safety nothing was installed.
echo     Try again. If this keeps happening, download the release manually
echo     from:
echo     https://github.com/%REPO%/releases/latest
echo     and verify it against SHA256SUMS.txt from the same release.
set "RC=1"
goto :Finish

:ConfigFailed
echo.
echo [X] Could not write the configuration file:
echo     "%CONFIG%"
set "RC=1"
goto :Finish

:Finish
if exist "%WORK%" rmdir /s /q "%WORK%" >nul 2>&1
echo.
if not defined NO_PAUSE pause
exit /b %RC%

REM --- Subroutines ---

:FindPython
set "PYTHON="
call :TryPython py -3.13
if defined PYTHON exit /b 0
call :TryPython py -3.12
if defined PYTHON exit /b 0
call :TryPython py -3.11
if defined PYTHON exit /b 0
call :TryPython py -3.10
if defined PYTHON exit /b 0
call :TryPython py -3
if defined PYTHON exit /b 0
call :TryPython python
if defined PYTHON exit /b 0
call :TryPython python3
if defined PYTHON exit /b 0
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%~fD\python.exe" set "PYTHON=%%~fD\python.exe"
)
if defined PYTHON exit /b 0
for /d %%D in ("%ProgramFiles%\Python3*") do (
    if exist "%%~fD\python.exe" set "PYTHON=%%~fD\python.exe"
)
if defined PYTHON exit /b 0
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do (
    if exist "%%~fD\python.exe" set "PYTHON=%%~fD\python.exe"
)
exit /b 0

:TryPython
set "CAND="
for /f "usebackq delims=" %%P in (`%* -c "import sys; print(sys.executable)" 2^>nul`) do set "CAND=%%P"
if not defined CAND exit /b 0
"%CAND%" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PYTHON=%CAND%"
exit /b 0

:FindNode
set "NODE_OK="
where node >nul 2>&1
if errorlevel 1 exit /b 0
for /f "delims=" %%N in ('where node 2^>nul') do set "NODE_DIR=%%~dpN"
if defined NODE_DIR set "PATH=%NODE_DIR%;%PATH%"
where npx >nul 2>&1
if errorlevel 1 exit /b 0
node -e "const v=process.versions.node.split('.').map(Number);process.exit(v[0]>=18?0:1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "NODE_OK=1"
exit /b 0

:InstallPython
where winget >nul 2>&1
if errorlevel 1 exit /b 1
winget install --id Python.Python.3.12 --exact --source winget --silent --accept-package-agreements --accept-source-agreements
exit /b %errorlevel%

:InstallNode
where winget >nul 2>&1
if errorlevel 1 exit /b 1
winget install --id OpenJS.NodeJS.LTS --exact --source winget --silent --accept-package-agreements --accept-source-agreements
exit /b %errorlevel%

:RefreshPath
set "NEWPATH="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do set "NEWPATH=%%P"
if defined NEWPATH set "PATH=%NEWPATH%"
set "PATH=%PATH%;%ProgramFiles%\nodejs;%APPDATA%\npm;%LOCALAPPDATA%\Programs\Python\Launcher"
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do set "PATH=%%~fD;%%~fD\Scripts;%PATH%"
for /d %%D in ("%ProgramFiles%\Python3*") do set "PATH=%%~fD;%%~fD\Scripts;%PATH%"
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do set "PATH=%%~fD;%%~fD\Scripts;%PATH%"
exit /b 0

:EnsurePip
"%PYTHON%" -m pip --version >nul 2>&1
if not errorlevel 1 exit /b 0
echo pip is missing; bootstrapping it...
"%PYTHON%" -m ensurepip --upgrade >nul 2>&1
"%PYTHON%" -m pip --version >nul 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:WriteConfig
if not exist "%USERPROFILE%\.config\blitz-unlock" mkdir "%USERPROFILE%\.config\blitz-unlock" >nul 2>&1
if not exist "%USERPROFILE%\.config\blitz-unlock" exit /b 1
if not exist "%CONFIG%" goto :WriteConfigNow
findstr /C:"privacy-block-telemetry" "%CONFIG%" >nul 2>&1
if errorlevel 1 goto :RewriteConfig
findstr /C:"update-badge" "%CONFIG%" >nul 2>&1
if not errorlevel 1 exit /b 0

:RewriteConfig
copy /y "%CONFIG%" "%CONFIG%.bak" >nul 2>&1
echo [!] Existing config is missing part of the current patch set.
echo     A backup was saved as config.yaml.bak.

:WriteConfigNow
>"%CONFIG%" (
    echo # blitz-unlock configuration
    echo enabled_patches:
    echo   - pro-subscriber
    echo   - cdp-pro-subscriber
    echo   - remove-ad-slots
    echo   - disable-autoupdate
    echo   - ota-suppress
    echo   - privacy-anon-machine-id
    echo   - privacy-machine-info-off
    echo   - privacy-crash-reports-off
    echo   - privacy-machine-segment-off
    echo   - privacy-install-ping-off
    echo   - privacy-machine-id-file
    echo   - privacy-block-telemetry
    echo   - update-badge
    echo disabled_patches:
    echo   - ad-block
)
if errorlevel 1 exit /b 1
echo [OK] Recommended patch configuration written.
exit /b 0

:ResetWork
if exist "%WORK%" rmdir /s /q "%WORK%" >nul 2>&1
mkdir "%WORK%" >nul 2>&1
if not exist "%WORK%" exit /b 1
exit /b 0

:DownloadReleaseWheel
echo.
echo Downloading the latest release...
call :ResetWork
if errorlevel 1 exit /b 1
mkdir "%WORK%\release" >nul 2>&1
call :DownloadFile "%WHEEL_ZIP%" "%WORK%\release.zip"
if errorlevel 1 exit /b 1
call :DownloadFile "%SUMS_URL%" "%WORK%\SHA256SUMS.txt"
if errorlevel 1 (
    echo [!] Release checksums are unavailable; using the source path instead.
    exit /b 1
)
call :VerifySHA256 "%WORK%\release.zip" "blitz-unlock-wheel.zip" "%WORK%\SHA256SUMS.txt"
if errorlevel 1 (
    set "CHECKSUM_FAILED=1"
    exit /b 1
)
call :ExtractZip "%WORK%\release.zip" "%WORK%\release"
if errorlevel 1 exit /b 1
for /f "delims=" %%W in ('dir /b /a-d "%WORK%\release\*.whl" 2^>nul') do set "WHEEL=%WORK%\release\%%W"
if not defined WHEEL exit /b 1
if not exist "%WHEEL%" exit /b 1
exit /b 0

:DownloadSource
echo.
echo Downloading the latest source...
call :ResetWork
if errorlevel 1 exit /b 1
call :DownloadFile "%SOURCE_ZIP%" "%WORK%\source.zip"
if errorlevel 1 exit /b 1
call :ExtractZip "%WORK%\source.zip" "%WORK%\source"
if errorlevel 1 exit /b 1
if not exist "%WORK%\source\blitz-unlock-main\pyproject.toml" exit /b 1
set "SRC=%WORK%\source\blitz-unlock-main"
exit /b 0

:DownloadFile
set "DL_URL=%~1"
set "DL_OUT=%~2"
where curl.exe >nul 2>&1
if errorlevel 1 goto :DownloadFilePS
curl.exe -fL --retry 3 --connect-timeout 20 --max-time 600 -o "%DL_OUT%" "%DL_URL%"
if not errorlevel 1 exit /b 0
:DownloadFilePS
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%DL_URL%' -OutFile '%DL_OUT%' } catch { exit 1 }"
if errorlevel 1 exit /b 1
exit /b 0

:ExtractZip
set "ZIP_FILE=%~1"
set "ZIP_DEST=%~2"
where tar.exe >nul 2>&1
if errorlevel 1 goto :ExtractZipPS
tar.exe -xf "%ZIP_FILE%" -C "%ZIP_DEST%"
if not errorlevel 1 exit /b 0
:ExtractZipPS
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Expand-Archive -LiteralPath '%ZIP_FILE%' -DestinationPath '%ZIP_DEST%' -Force } catch { exit 1 }"
if errorlevel 1 exit /b 1
exit /b 0

REM Verify a downloaded file against one entry in SHA256SUMS.txt.
REM %1 = file to hash, %2 = asset name in the checksum file, %3 = checksum file.
:VerifySHA256
"%PYTHON%" -c "import hashlib,pathlib,sys; rows=[l.split() for l in pathlib.Path(sys.argv[3]).read_text(encoding='utf-8').splitlines() if l.strip()]; want={p[1].lstrip('*'):p[0].lower() for p in rows if len(p)>=2}; got=hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest(); sys.exit(0 if want.get(sys.argv[2])==got else 1)" "%~1" "%~2" "%~3"
if errorlevel 1 exit /b 1
echo [OK] SHA-256 verified for %~2.
exit /b 0
