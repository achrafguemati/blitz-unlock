# Blitz CLI Installer — Windows (PowerShell)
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

# ── Dependencies ──────────────────────────────────────────────────────────────

Write-Step "Checking Python"
try {
    $py = &(python3 --version 2>$null)
    if ($py -match "Python \d") {
        Write-Ok "Python found: $py"
    } else { throw "no python" }
} catch {
    Write-Warn "Python not found — installing via winget ..."
    winget install --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements | Out-Null
    $env:PATH = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
    if (-not ((& python3 --version 2>$null) -match "Python \d")) {
        Write-Fail "Failed to install Python. Install manually from https://python.org."
    }
}

Write-Step "Checking Node.js"
if (Get-Command node -ErrorAction SilentlyContinue) {
    Write-Ok "Node.js found: $(node --version)"
} else {
    Write-Warn "Node.js not found — installing via winget ..."
    winget install --id OpenJS.NodeJS.LTS --silent --accept-package-agreements --accept-source-agreements | Out-Null
    $env:PATH = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        Write-Fail "Failed to install Node.js. Install manually from https://nodejs.org."
    }
}

# ── Clone or update the repository ────────────────────────────────────────────

Write-Step "Fetching blitz-cli source"
$Tmp = Join-Path $env:TEMP "blitz-cli-src"
if (Test-Path $Tmp) { Remove-Item $Tmp -Recurse -Force }
try {
    git clone --depth 1 "$Repo" $Tmp | Out-Null
} catch {
    Write-Fail "Failed to clone $Repo. Check the repository URL and your network."
}

# ── Install blitz-cli as a Python package ─────────────────────────────────────

Write-Step "Installing blitz-cli Python package"
& python3 -m pip install --upgrade pip | Out-Null
& python3 -m pip install "$Tmp" | Out-Null
Write-Ok "blitz-cli installed"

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
