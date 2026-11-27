Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
Set procEnv = WshShell.Environment("Process")
procEnv("WORKBENCH_MODE") = "production"
procEnv("WORKBENCH_PORT") = "18765"
wbDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = wbDir
pyExe = "C:\Users\gzk16\.workbuddy\binaries\python\envs\wechat\Scripts\python.exe"
srvPy = wbDir & "\server.py"
WshShell.Run """" & pyExe & """ """ & srvPy & """", 0, False
