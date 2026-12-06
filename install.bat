@echo off
setlocal EnableExtensions
title Blitz Unlock - automatic setup

REM Blitz Unlock - one-click Windows installer and updater.
REM
REM Double-click this file, or run it from a terminal:
REM   install.bat
REM   install.bat --dry-run
REM
REM It provisions a private Python and Node.js runtime when compatible
REM system installs are missing, installs the blitz-unlock package, and
REM runs the safe Blitz upgrade (install first, then patch). No
REM administrator rights are required. The upgrade verifies that Blitz
REM starts and rolls back automatically when it does not.

set "REPO=achrafguemati/blitz-unlock"
set "WHEEL_ZIP=https://github.com/%REPO%/releases/latest/download/blitz-unlock-wheel.zip"
set "SUMS_URL=https://github.com/%REPO%/releases/latest/download/SHA256SUMS.txt"
set "CONFIG=%USERPROFILE%\.config\blitz-unlock\config.yaml"
set "WORK=%TEMP%\blitz-unlock-setup-%RANDOM%-%RANDOM%"
set "PYTHON="
set "SRC="
set "WHEEL="
set "DRY_RUN="
set "VERBOSE="
set "NO_PAUSE="
set "CHECKSUM_FAILED="
set "RC=0"

REM Private, per-user runtimes. Used only when a compatible system Python or
REM Node.js is missing. Nothing here needs administrator rights or changes PATH
REM permanently.
if not defined LOCALAPPDATA set "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
set "RUNTIME=%LOCALAPPDATA%\blitz-unlock\runtime"
set "PY_DIR=%RUNTIME%\python"
set "NODE_DIR=%RUNTIME%\node"
set "PORTABLE_PYTHON="
set "PIP_TARGET="
set "PY_VERSION=3.14.10"
set "PY_EMBED_URL=https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip"
set "PY_EMBED_SHA256=90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
set "PIP_VERSION=26.3"
set "PIP_URL=https://files.pythonhosted.org/packages/07/25/ee8c38ae72d66b844ce8eb9711ba905dba21ca1a8a0c960057c41cd23337/pip-26.3-py3-none-any.whl"
set "PIP_SHA256=f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13"
set "NODE_VERSION=24.23.0"
set "NODE_ZIP_URL=https://nodejs.org/dist/v24.23.0/node-v24.23.0-win-x64.zip"
set "NODE_ZIP_SHA256=7f8cb5585b380e593928948c25f94dedea987f5f5a8d51fbbf3b2a1511cc8772"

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

echo Python 3.10+ was not found. Installing a private portable runtime...
call :InstallPortablePython
if defined PYTHON goto :PythonReady

echo Private runtime setup did not complete. Trying winget...
call :InstallPython
call :RefreshPath
call :FindPython
if defined PYTHON goto :PythonReady

echo.
echo [X] Python 3.10+ could not be installed automatically.
echo     Check your internet connection, then try again.
echo     Manual downloads:
echo       Python: https://www.python.org/downloads/windows/
echo       Node.js: https://nodejs.org/en/download
set "RC=1"
goto :Finish

:PythonReady
echo [OK] Python found.
"%PYTHON%" --version

REM --- Node.js ---
call :FindNode
if defined NODE_OK goto :NodeReady

echo Node.js 18+ was not found. Installing a private portable runtime...
call :InstallPortableNode
if defined NODE_OK goto :NodeReady

echo Private runtime setup did not complete. Trying winget...
call :InstallNode
call :RefreshPath
call :FindNode
if defined NODE_OK goto :NodeReady

echo.
echo [X] Node.js 18+ could not be installed automatically.
echo     It is required to repack Blitz's app.asar.
echo     Check your internet connection, then try again.
echo     Manual download: https://nodejs.org/en/download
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
if errorlevel 1 goto :DownloadFailed
goto :InstallWheel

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
if defined PORTABLE_PYTHON call :CleanPortablePackage
if defined PORTABLE_PYTHON (
    "%PYTHON%" -m pip install --disable-pip-version-check --no-warn-script-location --upgrade --target "%PIP_TARGET%" "%WHEEL%"
) else (
    "%PYTHON%" -m pip install --user --upgrade --no-warn-script-location "%WHEEL%"
)
if errorlevel 1 goto :PipFailed
cd /d "%TEMP%"
"%PYTHON%" -c "import blitz_cli; print('blitz-unlock ' + blitz_cli.__version__)"
if errorlevel 1 goto :PipFailed
goto :Installed

:InstallSource
echo.
echo Installing blitz-unlock from source...
call :EnsurePip
if errorlevel 1 goto :PipFailed
if defined PORTABLE_PYTHON call :CleanPortablePackage
if defined PORTABLE_PYTHON (
    "%PYTHON%" -m pip install --disable-pip-version-check --no-warn-script-location --upgrade --target "%PIP_TARGET%" "%SRC%"
) else (
    "%PYTHON%" -m pip install --user --upgrade --no-warn-script-location "%SRC%"
)
if errorlevel 1 goto :PipFailed
cd /d "%TEMP%"
"%PYTHON%" -c "import blitz_cli; print('blitz-unlock ' + blitz_cli.__version__)"
if errorlevel 1 goto :PipFailed
goto :Installed

:Installed
REM --- Recommended configuration ---
if defined DRY_RUN goto :RunUpgrade
call :WriteConfig
if errorlevel 1 goto :ConfigFailed
call :WriteLauncher

REM --- Safe Blitz upgrade ---
:RunUpgrade
REM A bundled wheel skips the download path, so make sure the controlled
REM working directory exists before the CLI runs.
call :ResetWork
if errorlevel 1 (
    echo [X] Could not create the temporary work directory.
    set "RC=1"
    goto :Finish
)
echo.
echo ============================================================
echo   Updating Blitz and applying patches
echo ============================================================
echo Blitz will be closed during the update.
echo.
REM Run from an empty, controlled directory so a stray blitz_cli package in
REM the current directory cannot shadow the installed one.
cd /d "%WORK%"
if errorlevel 1 (
    echo [X] Could not enter the temporary work directory.
    set "RC=1"
    goto :Finish
)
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
echo   "%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" status
echo   "%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" patch
echo   "%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" rollback
echo.
echo The launcher and any private runtime are stored under:
echo   "%LOCALAPPDATA%\blitz-unlock"
echo Uninstalling: run "blitz.cmd rollback" first, then follow the
echo Uninstall section in README (delete the private runtime or
echo uninstall the Python package).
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
echo The installer sets up a private Python and Node.js runtime if
echo compatible system installs are missing. It needs no administrator
echo rights and does not change PATH. It installs the latest blitz-unlock
echo release, updates Blitz, applies the recommended patches, and verifies
echo that Blitz starts. Every download is checked against a pinned or
echo published SHA-256 checksum; on a mismatch nothing is installed. If
echo patching breaks Blitz, it rolls back to the pristine files.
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
cd /d "%TEMP%" >nul 2>&1
if exist "%WORK%" rmdir /s /q "%WORK%" >nul 2>&1
echo.
if not defined NO_PAUSE pause
exit /b %RC%

REM --- Subroutines ---

:FindPython
set "PYTHON="
set "PORTABLE_PYTHON="
if exist "%PY_DIR%\python.exe" (
    call :WritePortablePth
    if not errorlevel 1 (
        "%PY_DIR%\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            "%PY_DIR%\python.exe" -m pip --version >nul 2>&1
            if not errorlevel 1 (
                set "PYTHON=%PY_DIR%\python.exe"
                set "PORTABLE_PYTHON=1"
                set "PIP_TARGET=%PY_DIR%\Lib\site-packages"
                exit /b 0
            )
        )
    )
)
if defined BLITZ_UNLOCK_FORCE_PORTABLE exit /b 0
call :TryPython py -3.14
if defined PYTHON exit /b 0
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
    if not defined PYTHON call :TryPythonExe "%%~fD\python.exe"
)
if defined PYTHON exit /b 0
for /d %%D in ("%ProgramFiles%\Python3*") do (
    if not defined PYTHON call :TryPythonExe "%%~fD\python.exe"
)
if defined PYTHON exit /b 0
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do (
    if not defined PYTHON call :TryPythonExe "%%~fD\python.exe"
)
exit /b 0

:TryPython
set "CAND="
for /f "usebackq delims=" %%P in (`%* -c "import sys; print(sys.executable)" 2^>nul`) do set "CAND=%%P"
if not defined CAND exit /b 0
call :TryPythonExe "%CAND%"
exit /b 0

:TryPythonExe
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PYTHON=%~1"
exit /b 0

:FindNode
set "NODE_OK="
if exist "%NODE_DIR%\node.exe" (
    "%NODE_DIR%\node.exe" -e "const v=process.versions.node.split('.').map(Number);process.exit(v[0]>=18?0:1)" >nul 2>&1
    if not errorlevel 1 (
        if exist "%NODE_DIR%\npx.cmd" (
            set "PATH=%NODE_DIR%;%PATH%"
            set "NODE_OK=1"
            exit /b 0
        )
    )
)
if defined BLITZ_UNLOCK_FORCE_PORTABLE exit /b 0
where node >nul 2>&1
if errorlevel 1 exit /b 0
for /f "delims=" %%N in ('where node 2^>nul') do call :TryNode "%%~fN"
exit /b 0

:TryNode
if defined NODE_OK exit /b 0
if not exist "%~1" exit /b 0
"%~1" -e "const v=process.versions.node.split('.').map(Number);process.exit(v[0]>=18?0:1)" >nul 2>&1
if errorlevel 1 exit /b 0
if not exist "%~dp1npx.cmd" exit /b 0
set "PATH=%~dp1;%PATH%"
set "NODE_OK=1"
exit /b 0

:InstallPortablePython
REM Download the official embeddable CPython build into a private, per-user
REM directory. The hash is pinned in this file; a changed download is refused.
if exist "%PY_DIR%\python.exe" (
    call :WritePortablePth
    if not errorlevel 1 (
        "%PY_DIR%\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            "%PY_DIR%\python.exe" -m pip --version >nul 2>&1
            if not errorlevel 1 (
                set "PYTHON=%PY_DIR%\python.exe"
                set "PORTABLE_PYTHON=1"
                set "PIP_TARGET=%PY_DIR%\Lib\site-packages"
                exit /b 0
            )
        )
    )
)
echo.
echo Downloading private Python %PY_VERSION%...
call :ResetWork
if errorlevel 1 exit /b 1
call :DownloadFile "%PY_EMBED_URL%" "%WORK%\python-embed.zip"
if errorlevel 1 exit /b 1
call :VerifyFileHashPS "%WORK%\python-embed.zip" "%PY_EMBED_SHA256%"
if errorlevel 1 (
    echo [!] Python download did not match its pinned SHA-256 checksum.
    exit /b 1
)
if exist "%PY_DIR%" rmdir /s /q "%PY_DIR%" >nul 2>&1
mkdir "%PY_DIR%" >nul 2>&1
if not exist "%PY_DIR%" exit /b 1
call :ExtractZip "%WORK%\python-embed.zip" "%PY_DIR%"
if errorlevel 1 exit /b 1
if not exist "%PY_DIR%\python314.zip" exit /b 1
REM The ._pth file isolates this interpreter from user site-packages and
REM PYTHONPATH, and puts the private site-packages directory on sys.path.
call :WritePortablePth
if errorlevel 1 exit /b 1
mkdir "%PY_DIR%\Lib\site-packages" >nul 2>&1
if not exist "%PY_DIR%\Lib\site-packages" exit /b 1
echo Downloading pip %PIP_VERSION%...
call :DownloadFile "%PIP_URL%" "%WORK%\pip.whl"
if errorlevel 1 exit /b 1
call :VerifyFileHashPS "%WORK%\pip.whl" "%PIP_SHA256%"
if errorlevel 1 (
    echo [!] pip download did not match its pinned SHA-256 checksum.
    exit /b 1
)
copy /y "%WORK%\pip.whl" "%WORK%\pip.zip" >nul 2>&1
call :ExtractZip "%WORK%\pip.zip" "%PY_DIR%\Lib\site-packages"
if errorlevel 1 exit /b 1
"%PY_DIR%\python.exe" -m pip --version >nul 2>&1
if errorlevel 1 exit /b 1
set "PYTHON=%PY_DIR%\python.exe"
set "PORTABLE_PYTHON=1"
set "PIP_TARGET=%PY_DIR%\Lib\site-packages"
exit /b 0

:InstallPortableNode
REM Download the official Node.js LTS zip into the same private runtime.
if exist "%NODE_DIR%\node.exe" (
    "%NODE_DIR%\node.exe" -e "const v=process.versions.node.split('.').map(Number);process.exit(v[0]>=18?0:1)" >nul 2>&1
    if not errorlevel 1 (
        if exist "%NODE_DIR%\npx.cmd" (
            set "PATH=%NODE_DIR%;%PATH%"
            set "NODE_OK=1"
            exit /b 0
        )
    )
)
echo.
echo Downloading private Node.js %NODE_VERSION%...
call :ResetWork
if errorlevel 1 exit /b 1
call :DownloadFile "%NODE_ZIP_URL%" "%WORK%\node.zip"
if errorlevel 1 exit /b 1
call :VerifyFileHashPS "%WORK%\node.zip" "%NODE_ZIP_SHA256%"
if errorlevel 1 (
    echo [!] Node.js download did not match its pinned SHA-256 checksum.
    exit /b 1
)
mkdir "%WORK%\node-extract" >nul 2>&1
if not exist "%WORK%\node-extract" exit /b 1
call :ExtractZip "%WORK%\node.zip" "%WORK%\node-extract"
if errorlevel 1 exit /b 1
set "NODE_EXTRACTED="
for /d %%D in ("%WORK%\node-extract\node-v*-win-x64") do set "NODE_EXTRACTED=%%~fD"
if not defined NODE_EXTRACTED exit /b 1
if exist "%NODE_DIR%" rmdir /s /q "%NODE_DIR%" >nul 2>&1
mkdir "%RUNTIME%" >nul 2>&1
move "%NODE_EXTRACTED%" "%NODE_DIR%" >nul 2>&1
if not exist "%NODE_DIR%\node.exe" (
    REM A move between drives can fail; copy the tree instead.
    xcopy "%NODE_EXTRACTED%" "%NODE_DIR%\" /e /i /q /h /y >nul 2>&1
)
if not exist "%NODE_DIR%\node.exe" exit /b 1
if not exist "%NODE_DIR%\npx.cmd" exit /b 1
"%NODE_DIR%\node.exe" -e "const v=process.versions.node.split('.').map(Number);process.exit(v[0]>=18?0:1)" >nul 2>&1
if errorlevel 1 exit /b 1
set "PATH=%NODE_DIR%;%PATH%"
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
set "PATH=%PATH%;%NODE_DIR%;%PY_DIR%;%PY_DIR%\Scripts;%ProgramFiles%\nodejs;%APPDATA%\npm;%LOCALAPPDATA%\Programs\Python\Launcher"
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do set "PATH=%%~fD;%%~fD\Scripts;%PATH%"
for /d %%D in ("%ProgramFiles%\Python3*") do set "PATH=%%~fD;%%~fD\Scripts;%PATH%"
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do set "PATH=%%~fD;%%~fD\Scripts;%PATH%"
exit /b 0

:EnsurePip
"%PYTHON%" -m pip --version >nul 2>&1
if not errorlevel 1 exit /b 0
if defined PORTABLE_PYTHON (
    echo [!] The private Python runtime is incomplete. Run this installer again.
    exit /b 1
)
echo pip is missing; bootstrapping it...
"%PYTHON%" -m ensurepip --upgrade >nul 2>&1
"%PYTHON%" -m pip --version >nul 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:CleanPortablePackage
REM Keep dependencies cached, but remove an older blitz-unlock copy so the
REM private target cannot accumulate stale package or dist-info directories.
if not defined PIP_TARGET exit /b 0
if exist "%PIP_TARGET%\blitz_cli" rmdir /s /q "%PIP_TARGET%\blitz_cli" >nul 2>&1
for /d %%D in ("%PIP_TARGET%\blitz_unlock-*.dist-info") do rmdir /s /q "%%~fD" >nul 2>&1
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

:WritePortablePth
if not exist "%PY_DIR%" exit /b 1
>"%PY_DIR%\python314._pth" (
    echo python314.zip
    echo .
    echo Lib\site-packages
)
if errorlevel 1 exit /b 1
exit /b 0

:WriteLauncher
set "BIN=%LOCALAPPDATA%\blitz-unlock\bin"
if not exist "%BIN%" mkdir "%BIN%" >nul 2>&1
if not exist "%BIN%" exit /b 0
> "%BIN%\blitz.cmd" echo @echo off
>> "%BIN%\blitz.cmd" echo cd /d "%LOCALAPPDATA%\blitz-unlock"
>> "%BIN%\blitz.cmd" echo "%PYTHON%" -m blitz_cli %%*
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
    echo [!] Release checksums are unavailable; refusing to install.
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

:DownloadFile
set "DL_URL=%~1"
set "DL_OUT=%~2"
where curl.exe >nul 2>&1
if errorlevel 1 goto :DownloadFilePS
curl.exe -fL --retry 3 --connect-timeout 20 --max-time 600 -o "%DL_OUT%" "%DL_URL%"
if not errorlevel 1 (
    set "DL_URL="
    set "DL_OUT="
    exit /b 0
)
:DownloadFilePS
REM Pass paths through the environment so an apostrophe in a profile name
REM cannot break the PowerShell command.
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri $env:DL_URL -OutFile $env:DL_OUT } catch { exit 1 }"
if errorlevel 1 (
    set "DL_URL="
    set "DL_OUT="
    exit /b 1
)
set "DL_URL="
set "DL_OUT="
exit /b 0

:ExtractZip
set "ZIP_FILE=%~1"
set "ZIP_DEST=%~2"
where tar.exe >nul 2>&1
if errorlevel 1 goto :ExtractZipPS
tar.exe -xf "%ZIP_FILE%" -C "%ZIP_DEST%"
if not errorlevel 1 (
    set "ZIP_FILE="
    set "ZIP_DEST="
    exit /b 0
)
:ExtractZipPS
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Expand-Archive -LiteralPath $env:ZIP_FILE -DestinationPath $env:ZIP_DEST -Force } catch { exit 1 }"
if errorlevel 1 (
    set "ZIP_FILE="
    set "ZIP_DEST="
    exit /b 1
)
set "ZIP_FILE="
set "ZIP_DEST="
exit /b 0

REM Verify a file against a pinned SHA-256 before Python is available.
REM %1 = file, %2 = expected lowercase hex digest.
:VerifyFileHashPS
set "BLITZ_HASH_FILE=%~1"
set "BLITZ_HASH_EXPECTED=%~2"
echo [debug] hash file: %BLITZ_HASH_FILE%
if exist "%BLITZ_HASH_FILE%" (
    for %%F in ("%BLITZ_HASH_FILE%") do echo [debug] hash size: %%~zF
) else (
    echo [debug] hash file is missing
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { Start-Sleep -Seconds 2; $h=(Get-FileHash -Algorithm SHA256 -LiteralPath $env:BLITZ_HASH_FILE).Hash.ToLowerInvariant() } catch { Write-Host ('HASH_ERROR=' + $_.Exception.Message); exit 2 }; Write-Host ('HASH_ACTUAL=' + $h); Write-Host ('HASH_EXPECTED=' + $env:BLITZ_HASH_EXPECTED); if (-not $h -or $h -ne $env:BLITZ_HASH_EXPECTED) { exit 1 }"
if errorlevel 1 (
    set "BLITZ_HASH_FILE="
    set "BLITZ_HASH_EXPECTED="
    exit /b 1
)
set "BLITZ_HASH_FILE="
set "BLITZ_HASH_EXPECTED="
exit /b 0

REM Verify a downloaded file against one entry in SHA256SUMS.txt.
REM %1 = file to hash, %2 = asset name in the checksum file, %3 = checksum file.
:VerifySHA256
"%PYTHON%" -c "import hashlib,pathlib,sys; rows=[l.split() for l in pathlib.Path(sys.argv[3]).read_text(encoding='utf-8').splitlines() if l.strip()]; want={p[1].lstrip('*'):p[0].lower() for p in rows if len(p)>=2}; got=hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest(); sys.exit(0 if want.get(sys.argv[2])==got else 1)" "%~1" "%~2" "%~3"
if errorlevel 1 exit /b 1
echo [OK] SHA-256 verified for %~2.
exit /b 0
