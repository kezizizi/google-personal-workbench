Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
wbDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set procEnv = shell.Environment("Process")
shell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & wbDir & "\start_workbench.ps1"" -NoBrowser", 0, False
