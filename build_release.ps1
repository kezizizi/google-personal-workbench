param(
    [string]$OutputPath = (Join-Path $PSScriptRoot "dist\personal-workbench.zip")
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

# Only these source files and public templates can enter the ZIP.
$files = @(
    ".env.example"
    "1_state/ACTIVE_PROJECTS.sample.json"
    "config/google_config.example.json"
    "scripts/GTASKS_SETUP.md"
    "scripts/gtasks_cli.py"
    "scripts/wechat_collector.py"
    "workbench/action_graph.py"
    "workbench/attachment_binder.py"
    "workbench/config.py"
    "workbench/dsh_dispatch.py"
    "workbench/google_sync.py"
    "workbench/llm_service.py"
    "workbench/orca_models.json"
    "workbench/orca_service.py"
    "workbench/pachat_service.py"
    "workbench/register_startup.ps1"
    "workbench/server.py"
    "workbench/start_workbench.ps1"
    "workbench/start_workbench.vbs"
    "workbench/storage.py"
    "workbench/system_picker.py"
    "workbench/static/action_canvas.js"
    "workbench/static/app.js"
    "workbench/static/icons.js"
    "workbench/static/index.html"
    "workbench/static/styles.css"
    "一键启动.bat"
    "环境检测.bat"
    "RELEASE_README.md"
)

$destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ([IO.Path]::GetExtension($destination) -ine ".zip") { throw "OutputPath must end in .zip." }
$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
$tempZip = "$destination.$([guid]::NewGuid()).tmp"
try {
    $zip = [IO.Compression.ZipFile]::Open($tempZip, [IO.Compression.ZipArchiveMode]::Create, [Text.Encoding]::UTF8)
    try {
        foreach ($file in $files) {
            $source = Get-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Force
            $entry = $source
            while ($entry -and $entry.FullName -ne $PSScriptRoot) {
                if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw "Release source is a reparse point: $($entry.FullName)"
                }
                $entry = if ($entry -is [IO.DirectoryInfo]) { $entry.Parent } else { $entry.Directory }
            }
            if (-not $entry -or $source.PSIsContainer) { throw "Invalid release source: $file" }
            $name = if ($file -eq "RELEASE_README.md") { "README.md" } else { $file }
            $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $source.FullName, $name)
        }
    } finally {
        $zip.Dispose()
    }
    if ([IO.File]::Exists($destination)) {
        [IO.File]::Replace($tempZip, $destination, [NullString]::Value)
    } else {
        [IO.File]::Move($tempZip, $destination)
    }
    Write-Output "Release ZIP: $destination"
} finally {
    if ([IO.File]::Exists($tempZip)) { [IO.File]::Delete($tempZip) }
}
