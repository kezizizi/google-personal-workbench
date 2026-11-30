param(
    [ValidateSet("Nuitka", "PyInstaller")][string]$Packager = "Nuitka",
    [string]$Python = "python",
    [string]$OutputPath = (Join-Path $PSScriptRoot "dist\workbench-commercial.zip")
)

$ErrorActionPreference = "Stop"
$build = Join-Path ([IO.Path]::GetTempPath()) ("workbench-build-" + [Guid]::NewGuid())
$null = New-Item -ItemType Directory -Path $build
Push-Location $PSScriptRoot
try {
    $module = if ($Packager -eq "Nuitka") { "nuitka" } else { "PyInstaller" }
    & $Python -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('$module') else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "$Packager is missing. Install it in a clean Python venv and pass -Python <venv-python.exe>. See RELEASE_README.md."
    }
    $sourceZip = Join-Path $build "source.zip"
    $stagedSource = Join-Path $build "source"
    & $Python scripts/package_release.py $sourceZip
    if ($LASTEXITCODE -ne 0) { throw "Source staging failed." }
    & $Python -m zipfile -e $sourceZip $stagedSource
    if ($LASTEXITCODE -ne 0) { throw "Source extraction failed." }
    $stagedApp = Join-Path $stagedSource "app"
    $entry = Join-Path $stagedApp "workbench/server.py"
    $static = Join-Path $stagedApp "workbench/static"
    $models = Join-Path $stagedApp "workbench/orca_models.json"
    $zones = Join-Path $stagedApp "workbench/timezones.zip"
    $skills = Join-Path $stagedApp "skills"
    if ($Packager -eq "PyInstaller") {
        $buildArgs = @("--noconfirm", "--clean", "--noupx", "--onefile", "--name", "workbench",
            "--paths", $stagedSource, "--paths", $stagedApp,
            "--specpath", $build, "--workpath", (Join-Path $build "build"), "--distpath", $build,
            "--add-data", "$static;workbench/static", "--add-data", "$models;workbench",
            "--add-data", "$zones;workbench",
            "--add-data", "$skills;skills", $entry)
        $binary = Join-Path $build "workbench.exe"
    } else {
        $buildArgs = @("--standalone", "--msvc=latest", "--assume-yes-for-downloads", "--output-dir=$build",
            "--output-filename=workbench.exe", "--include-data-dir=$static=workbench/static",
            "--include-data-files=$models=workbench/orca_models.json",
            "--include-data-files=$zones=workbench/timezones.zip",
            "--include-data-dir=$skills=skills",
            "--include-module=updater", "--include-module=scripts.wechat_collector", $entry)
        $binary = Join-Path $build "server.dist"
    }
    Push-Location $stagedApp
    try {
        $originalPythonPath = $env:PYTHONPATH
        $env:PYTHONPATH = "$stagedApp;$stagedSource"
        & $Python -m $module @buildArgs
        if ($LASTEXITCODE -ne 0) { throw "$Packager failed with exit code $LASTEXITCODE." }
    } finally {
        $env:PYTHONPATH = $originalPythonPath
        Pop-Location
    }
    & $Python scripts/package_release.py $OutputPath --binary $binary
    if ($LASTEXITCODE -ne 0) { throw "Release ZIP creation failed." }
} finally {
    Pop-Location
    $resolvedBuild = (Resolve-Path -LiteralPath $build).Path
    $resolvedTemp = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\')
    if ((Split-Path -Parent $resolvedBuild) -eq $resolvedTemp -and (Split-Path -Leaf $resolvedBuild) -like "workbench-build-*") {
        Remove-Item -LiteralPath $resolvedBuild -Recurse -Force
    }
}
