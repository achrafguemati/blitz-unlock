# Blitz Unlock - Windows PowerShell bootstrap.
#
# Preferred: download install.bat from the latest release and double-click it.
# This script exists for the one-line PowerShell flow:
#
#   iwr -useb https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.ps1 | iex
#
# It downloads the standalone installer and its release checksums, verifies the
# SHA-256 digest, and only then hands over to it. The batch file provisions
# private Python/Node.js runtimes when needed, installs the latest verified
# package, applies the recommended patches, verifies Blitz, and rolls back on
# failure. No administrator rights are required.

$ErrorActionPreference = "Stop"

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
} catch {
    # Older .NET versions may not expose Tls12; the default is still usable.
}

$repo = "achrafguemati/blitz-unlock"
$releaseUrl = "https://github.com/$repo/releases/latest/download/install.bat"
$sumsUrl = "https://github.com/$repo/releases/latest/download/SHA256SUMS.txt"
$destination = Join-Path $env:TEMP "blitz-unlock-install.bat"
$sumsPath = Join-Path $env:TEMP "blitz-unlock-SHA256SUMS.txt"

Write-Host ""
Write-Host "  Blitz Unlock - Windows installer" -ForegroundColor Cyan
Write-Host ""

try {
    Invoke-WebRequest -UseBasicParsing -Uri $releaseUrl -OutFile $destination
    Invoke-WebRequest -UseBasicParsing -Uri $sumsUrl -OutFile $sumsPath
} catch {
    Remove-Item -LiteralPath $destination, $sumsPath -Force -ErrorAction SilentlyContinue
    Write-Host "  Could not download the latest release and its checksums." -ForegroundColor Red
    Write-Host "  Download install.bat manually from:" -ForegroundColor Red
    Write-Host "  https://github.com/$repo/releases/latest" -ForegroundColor Red
    throw "Blitz Unlock installer download failed."
}

$expected = $null
foreach ($line in Get-Content -LiteralPath $sumsPath) {
    $parts = $line.Trim() -split '\s+', 2
    if ($parts.Count -eq 2) {
        $name = $parts[1].Trim()
        if ($name.StartsWith("*")) {
            $name = $name.Substring(1)
        }
        if ($name -eq "install.bat") {
            $expected = $parts[0].Trim().ToLowerInvariant()
        }
    }
}

if (-not $expected) {
    Remove-Item -LiteralPath $destination, $sumsPath -Force -ErrorAction SilentlyContinue
    throw "The release checksum file does not list install.bat. Nothing was run."
}

$sha = [System.Security.Cryptography.SHA256]::Create()
$stream = [System.IO.File]::OpenRead($destination)
try {
    $actual = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace("-", "").ToLowerInvariant()
} finally {
    $stream.Dispose()
    $sha.Dispose()
}
if ($actual -ne $expected) {
    Remove-Item -LiteralPath $destination, $sumsPath -Force -ErrorAction SilentlyContinue
    throw "install.bat did not match its published SHA-256 checksum. Nothing was run."
}

Remove-Item -LiteralPath $sumsPath -Force -ErrorAction SilentlyContinue

try {
    & $destination @args --yes
    if ($LASTEXITCODE -ne 0) {
        throw "Blitz Unlock installer failed with exit code $LASTEXITCODE."
    }
} finally {
    Remove-Item -LiteralPath $destination -Force -ErrorAction SilentlyContinue
}
