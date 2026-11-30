Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
wbDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set procEnv = shell.Environment("Process")
If WScript.Arguments.Count > 0 Then
    procEnv("WORKBENCH_PROFILE") = WScript.Arguments(0)
    If procEnv("WORKBENCH_PROFILE") = "private" And procEnv("WORKBENCH_MODE") <> "test" Then
        procEnv("WORKBENCH_PORT") = "19065"
    End If
End If
shell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & wbDir & "\start_workbench.ps1"" -NoBrowser", 0, False
