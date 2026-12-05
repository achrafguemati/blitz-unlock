# Blitz Unlock Installer — Windows (PowerShell)
# Run with: iwr -useb https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.ps1 | iex
#
# Installs blitz-unlock as a Python package and runs it against your Blitz install.
$ErrorActionPreference = "Stop"

if ($env:BLITZ_CLI_REPO -ne $null -and $env:BLITZ_CLI_REPO -ne "") {
    $Repo = $env:BLITZ_CLI_REPO
} else {
    $Repo = "https://github.com/achrafguemati/blitz-unlock.git"
}

function Write-Step { Write-Host "`n>> $args" -ForegroundColor Cyan }
function Write-Ok   { Write-Host "   $args" -ForegroundColor Green }
function Write-Warn { Write-Host "   $args" -ForegroundColor Yellow }
function Write-Fail { Write-Host "   $args" -ForegroundColor Red }

# ── Find Python executable ──────────────────────────────────────────────────────

function Find-Python {
    foreach ($cmd in @("python3", "python")) {
        if (Get-Command $cmd -ErrorAction SilentlyContinue) {
            $ver = & $cmd --version 2>$null
            if ($ver -match "Python \d") {
                return $cmd
            }
        }
    }
    return $null
}

# ── Dependencies ──────────────────────────────────────────────────────────────

Write-Step "Checking Python"
$PyCmd = Find-Python
if ($PyCmd) {
    Write-Ok "Python found: $PyCmd"
} else {
    Write-Warn "Python not found - installing via winget ..."
    winget install --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements | Out-Null
    $env:PATH = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:PATH = $env:PATH + ";" + $userPath
    $PyCmd = Find-Python
    if (-not $PyCmd) {
        Write-Fail "Failed to install Python. Install manually from https://python.org."
    }
}

Write-Step "Checking Node.js"
if (Get-Command node -ErrorAction SilentlyContinue) {
    Write-Ok "Node.js found: $(node --version)"
} else {
    Write-Warn "Node.js not found - installing via winget ..."
    winget install --id OpenJS.NodeJS.LTS --silent --accept-package-agreements --accept-source-agreements | Out-Null
    $env:PATH = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:PATH = $env:PATH + ";" + $userPath
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        Write-Fail "Failed to install Node.js. Install manually from https://nodejs.org."
    }
}

# ── Clone or update the repository ──────────────────────────────────────────────

Write-Step "Fetching blitz-unlock source"
$Tmp = Join-Path $env:TEMP "blitz-unlock-src"
if (Test-Path $Tmp) { Remove-Item $Tmp -Recurse -Force }
try {
    git clone --depth 1 "$Repo" $Tmp | Out-Null
} catch {
    Write-Fail "Failed to clone $Repo. Check the repository URL and your network."
}

# ── Install blitz-unlock as a Python package ────────────────────────────────────

Write-Step "Installing blitz-unlock Python package"
& $PyCmd -m pip install --upgrade pip | Out-Null
& $PyCmd -m pip install --user "$Tmp" | Out-Null
Write-Ok "blitz-unlock installed"

# Add user Scripts directory to PATH so the `blitz` console script works.
$pyVer = & $PyCmd --version 2>$null
$userScripts = $null
if ($pyVer -match "Python (\d+)\.(\d+)") {
    $major = $Matches[1]
    $minor = $Matches[2]
    $profile = [System.Environment]::GetFolderPath("UserProfile")
    $local   = $env:LOCALAPPDATA
    $c1 = $local + "\Python\Python" + $major + $minor + "\Scripts"
    $c2 = $local + "\Programs\Python\Python" + $major + $minor + "\Scripts"
    $c3 = $profile + "\AppData\Local\Python\pythoncore-" + $major + "." + $minor + "-64\Scripts"
    $c4 = $profile + "\AppData\Roaming\Python\Python" + $major + "\Scripts"
    $candidates = @($c1, $c2, $c3, $c4)
    foreach ($c in $candidates) {
        if (Test-Path $c) { $userScripts = $c; break }
    }
}
if (-not $userScripts) {
    $found = Get-ChildItem -Path $env:LOCALAPPDATA -Filter "blitz.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $userScripts = $found.DirectoryName }
}
if ($userScripts) {
    $currentPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:PATH = $userScripts + ";" + $env:PATH
    [System.Environment]::SetEnvironmentVariable("Path", $env:PATH, "User")
    Write-Ok "Added $userScripts to PATH"
} else {
    Write-Warn "Could not find Python user Scripts directory. You may need to add it to PATH manually to run 'blitz'."
}

# ── Run ───────────────────────────────────────────────────────────────────────

Write-Step "Patching Blitz"
& blitz

Write-Host ""
Write-Host "  blitz              Re-download, install, and patch Blitz" -ForegroundColor DarkGray
Write-Host "  blitz patch        Patch an existing Blitz installation" -ForegroundColor DarkGray
Write-Host "  blitz patch <file> Patch using a local Blitz installer"  -ForegroundColor DarkGray
Write-Host "  blitz status       Show installation and version status"   -ForegroundColor DarkGray
Write-Host "  blitz rollback     Roll back to the last backup snapshot"  -ForegroundColor DarkGray
Write-Host ""
