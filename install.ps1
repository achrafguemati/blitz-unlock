# Blitz Unlock Installer — Windows (PowerShell)
# Run with: iwr -useb https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.ps1 | iex
#
# Installs blitz-unlock, checks Blitz version, updates if needed, and applies Pro patches automatically.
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
    Write-Warn "Python not found - installing via winget"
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
    Write-Warn "Node.js not found - installing via winget"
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

# Add user Scripts directory to PATH so the blitz console script works.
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
    Write-Warn "Could not find Python user Scripts directory. You may need to add it to PATH manually to run blitz."
}

# ── Check installed Blitz version ───────────────────────────────────────────────

Write-Step "Checking Blitz installation"
$blitzInstalled = $false
$blitzVersion   = $null

# Search for Blitz ASAR at common locations
$asarCandidatePaths = @(
    Join-Path $env:LOCALAPPDATA "Programs\Blitz\resources\app.asar",
    Join-Path $env:LOCALAPPDATA "Blitz\resources\app.asar",
    Join-Path $env:ProgramFiles "Blitz\resources\app.asar",
    Join-Path $env:ProgramFiles(x86) "Blitz\resources\app.asar",
    "C:\Blitz\resources\app.asar",
)

foreach ($asarPath in $asarCandidatePaths) {
    if (Test-Path $asarPath) {
        $blitzInstalled = $true
        $status = & blitz status 2>$null
        if ($status -match "Blitz version:\s+([\d.]+)") {
            $blitzVersion = $Matches[1]
        }
        break
    }
}

if (-not $blitzInstalled) {
    Write-Warn "Blitz is not installed."
    Write-Ok "You can install Blitz manually from https://blitz.gg/download"
    Write-Ok "Then re-run this installer to apply patches."
    Write-Ok ""
    Write-Ok "Supported Blitz versions for patching: 1.4.2, 1.4.3"
    Write-Ok "Your installed version (if any) may not be compatible."
    exit 0
} elseif ($blitzVersion) {
    Write-Ok "Blitz already installed: version $blitzVersion"
    $needsInstall = $false
} else {
    Write-Warn "Blitz installed but version could not be detected. Will patch anyway."
    $needsInstall = $false
}

# ── Version compatibility check ─────────────────────────────────────────────

$supportedVersions = @("1.4.2", "1.4.3")
$versionSupported = $false
foreach ($sv in $supportedVersions) {
    if ($blitzVersion -eq $sv) {
        $versionSupported = $true
        break
    }
}

if (-not $versionSupported -and $blitzVersion) {
    Write-Fail ""
    Write-Fail "!!! WARNING !!!"
    Write-Fail "Your Blitz version ($blitzVersion) is NOT supported by this patcher."
    Write-Fail "Supported versions: $($supportedVersions -join ', ')"
    Write-Fail "Patching an unsupported version WILL BREAK Blitz and prevent it from launching."
    Write-Fail ""
    Write-Fail "The patches were written for Blitz 1.4.x source code."
    Write-Fail "Blitz 3.0.35 has completely different source code."
    Write-Fail ""
    $confirm = Read-Host "Do you want to patch anyway? (y/n)"
    if ($confirm -ne "y" -and $confirm -ne "Y") {
        Write-Ok "Patch aborted. Blitz files left unchanged."
        Write-Ok "Run Blitz normally - it should work with the original files."
        exit 0
    }
    Write-Warn "Proceeding at your own risk..."
}

# ── Install Blitz if needed ─────────────────────────────────────────────────────

if ($needsInstall) {
    Write-Fail ""
    Write-Fail "!!! WARNING !!!"
    Write-Fail "Blitz is not installed."
    Write-Fail "If you install Blitz now, you will get Blitz 3.0.35 (latest)."
    Write-Fail "This patcher ONLY supports Blitz 1.4.2 and 1.4.3."
    Write-Fail "Patches will NOT work on Blitz 3.0.35."
    Write-Fail ""
    Write-Fail "To use blitz-unlock, you need Blitz version 1.4.2 or 1.4.3."
    Write-Fail ""
    $confirm = Read-Host "Do you want to install Blitz anyway? (y/n)"
    if ($confirm -ne "y" -and $confirm -ne "Y") {
        Write-Ok "Blitz install aborted."
        Write-Ok "Install Blitz 1.4.2 or 1.4.3 manually, then re-run this installer."
        exit 0
    }

    Write-Step "Installing Blitz"
    $urlOut = & $PyCmd -c "
import requests, re
r = requests.get('https://blitz-main.blitz.gg/latest.yml', timeout=15)
m = re.search(r'^path:\s*(\S+\.exe)', r.text, re.MULTILINE)
print('https://blitz-main.blitz.gg/' + m.group(1).strip())
" 2>$null
    if ($urlOut) {
        $installerUrl = $urlOut.Trim()
        Write-Ok "Downloading Blitz installer from $installerUrl"
        $installer = Join-Path $env:TEMP "Blitz-Installer.exe"
        iwr -useb $installerUrl -OutFile $installer
        & blitz install "$installer"
        Write-Ok "Blitz installed"
    } else {
        Write-Warn "Could not determine installer URL. Running blitz install directly."
        & blitz install
    }
} else {
    Write-Step "Skipping Blitz install (already present)"
}

# ── Auto-configure Pro patches ──────────────────────────────────────────────────

Write-Step "Configuring Pro patches"
$configDir = Join-Path $env:USERPROFILE ".config\blitz-unlock"
if (-not (Test-Path $configDir)) {
    New-Item -ItemType Directory -Path $configDir -Force | Out-Null
}
$configPath = Join-Path $configDir "config.yaml"
$configContent = "enabled_patches:`n  - pro-subscriber`n  - cdp-ad-block`n  - remove-ad-slots`ndisabled_patches:`n  - cdp-pro-subscriber"
$configContent | Set-Content $configPath
Write-Ok "Config written to $configPath"

# ── Apply patches ───────────────────────────────────────────────────────────────

Write-Step "Applying patches to Blitz"
& $PyCmd -m blitz_cli.cli patch --config $configPath
if ($LASTEXITCODE -eq 0) {
    Write-Ok "Patching complete - patches applied to Blitz source."
} else {
    Write-Fail "Patching failed. Run blitz patch --config $configPath --verbose for details."
}

# ── Auto-verify Blitz launches ───────────────────────────────────────────────

Write-Step "Verifying Blitz launches after patching"

$blitzExe = Join-Path $env:LOCALAPPDATA "Programs\Blitz\Blitz.exe"
if (Test-Path $blitzExe) {
    Write-Ok "Found Blitz.exe at $blitzExe"
    Write-Ok "Launching Blitz to verify it starts..."
    $blitzProc = Start-Process -FilePath $blitzExe -NoNewWindow -PassThru -ErrorAction SilentlyContinue
    if (-not $blitzProc) {
        Write-Warn "Could not launch Blitz.exe."
    } else {
        # Wait up to 10 seconds to see if Blitz stays running.
        $waited = 0
        while ($waited -lt 10 -and -not $blitzProc.HasExited) {
            Start-Sleep -Milliseconds 500
            $waited += 500
        }
        if ($blitzProc.HasExited) {
            $exitCode = $blitzProc.ExitCode
            Write-Fail "Blitz exited immediately with code $exitCode."
            Write-Fail "The patched Blitz does not work correctly."
            Write-Ok ""
            Write-Ok "Rolling back to original Blitz files..."
            & $PyCmd -m blitz_cli.cli rollback
            if ($LASTEXITCODE -eq 0) {
                Write-Ok "Rollback complete. Original Blitz files restored."
                Write-Ok "Run Blitz normally - it should work with the original files."
            } else {
                Write-Fail "Rollback failed. Run: blitz rollback --verbose"
            }
        } else {
            Write-Ok "OK: Blitz launched successfully."
            # Try to close it gracefully
            try { $blitzProc.CloseMainWindow() | Out-Null } catch {}
            try { Stop-Process -Id $blitzProc.Id -Force -ErrorAction SilentlyContinue } catch {}
        }
    }
} else {
    Write-Warn "Blitz.exe not found at $blitzExe"
    Write-Warn "Cannot auto-verify. Run Blitz manually to confirm it works."
    Write-Ok "If Blitz fails to launch, run: blitz rollback"
}

Write-Host ""
Write-Host "  blitz status       Show installation and version status" -ForegroundColor DarkGray
Write-Host "  blitz rollback     Roll back to the last backup snapshot" -ForegroundColor DarkGray
Write-Host "  blitz verify       Test if Blitz launches correctly" -ForegroundColor DarkGray
Write-Host ""
