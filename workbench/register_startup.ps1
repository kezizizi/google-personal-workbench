param(
    [ValidateSet("private", "portable")][string]$Profile = "private",
    [string]$PythonExecutable
)

$portable = Test-Path -LiteralPath (Join-Path $PSScriptRoot "app\VERSION") -PathType Leaf
if ($portable -and $Profile -ne "portable") {
    throw "Use launcher.py --register-startup in the portable installation."
}
$startupDir = [Environment]::GetFolderPath("Startup")
$name = if ($Profile -eq "portable") { "PersonalWorkbenchPortable.lnk" } else { "GooglePersonalWorkbench.lnk" }
$shortcutPath = Join-Path $startupDir $name
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
if ($portable) {
    if (-not $PythonExecutable) { throw "Use launcher.py --register-startup in the portable installation." }
    $sc.TargetPath = $PythonExecutable
    $sc.Arguments = '"' + (Join-Path $PSScriptRoot "launcher.py") + '" --no-browser'
} else {
    $sc.TargetPath = "wscript.exe"
    $sc.Arguments = '"' + (Join-Path $PSScriptRoot "start_workbench.vbs") + '" ' + $Profile
}
$sc.WorkingDirectory = $PSScriptRoot
$sc.Description = if ($Profile -eq "portable") { "Start Personal Workbench Portable at login" } else {
    "Start Google Personal Workbench at login (http://127.0.0.1:19065)"
}
$sc.Save()
Write-Output "Created Startup shortcut: $shortcutPath"
