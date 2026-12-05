# Blitz Unlock - Windows PowerShell bootstrap.
#
# Preferred: download install.bat from the latest release and double-click it.
# This script exists for the one-line PowerShell flow:
#
#   iwr -useb https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.ps1 | iex
#
# It downloads the standalone installer and hands over to it. The batch file
# installs Python/Node.js when needed, installs the latest package, applies the
# recommended patches, verifies Blitz, and rolls back on failure.

$ErrorActionPreference = "Stop"

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
} catch {
    # Older .NET versions may not expose Tls12; the default is still usable.
}

$repo = "achrafguemati/blitz-unlock"
$releaseUrl = "https://github.com/$repo/releases/latest/download/install.bat"
$sourceUrl = "https://raw.githubusercontent.com/$repo/main/install.bat"
$destination = Join-Path $env:TEMP "blitz-unlock-install.bat"

Write-Host ""
Write-Host "  Blitz Unlock - Windows installer" -ForegroundColor Cyan
Write-Host ""

try {
    Invoke-WebRequest -UseBasicParsing -Uri $releaseUrl -OutFile $destination
} catch {
    Write-Host "  Release asset unavailable; using the latest source installer." -ForegroundColor Yellow
    Invoke-WebRequest -UseBasicParsing -Uri $sourceUrl -OutFile $destination
}

& $destination @args --yes
if ($LASTEXITCODE -ne 0) {
    throw "Blitz Unlock installer failed with exit code $LASTEXITCODE."
}
