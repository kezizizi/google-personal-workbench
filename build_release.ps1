param(
    [string]$OutputPath = (Join-Path $PSScriptRoot "dist\personal-workbench.zip"),
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    & npm.cmd ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed with exit code $LASTEXITCODE." }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "Frontend build failed with exit code $LASTEXITCODE." }
} finally {
    Pop-Location
}
& $Python (Join-Path $PSScriptRoot "scripts/package_release.py") $OutputPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
