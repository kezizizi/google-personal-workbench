param(
    [string]$PythonExecutable
)

$packaged = Test-Path -LiteralPath (Join-Path $PSScriptRoot "app\VERSION") -PathType Leaf
$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "PersonalWorkbench.lnk"
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
if ($packaged) {
    if (-not $PythonExecutable) { throw "Use launcher.py --register-startup in the installed application." }
    $sc.TargetPath = $PythonExecutable
    $sc.Arguments = '"' + (Join-Path $PSScriptRoot "launcher.py") + '" --no-browser'
} else {
    $sc.TargetPath = "wscript.exe"
    $sc.Arguments = '"' + (Join-Path $PSScriptRoot "start_workbench.vbs") + '"'
}
$sc.WorkingDirectory = $PSScriptRoot
$sc.Description = "Start Personal Workbench at login"
$sc.Save()
Write-Output "Created Startup shortcut: $shortcutPath"
