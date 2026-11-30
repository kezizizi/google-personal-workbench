param(
    [string]$OutputPath = (Join-Path $PSScriptRoot "dist\personal-workbench.zip"),
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
& $Python (Join-Path $PSScriptRoot "scripts/package_release.py") $OutputPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
