$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "GooglePersonalWorkbench.lnk"
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
$sc.TargetPath = "wscript.exe"
$sc.Arguments = '"e:\Kezi\9-vibecoding\谷歌个人工作台\workbench\start_workbench.vbs"'
$sc.WorkingDirectory = "e:\Kezi\9-vibecoding\谷歌个人工作台\workbench"
$sc.Description = "Start Google Personal Workbench at login (http://127.0.0.1:18765)"
$sc.Save()
Write-Output "Created Startup shortcut: $shortcutPath"
