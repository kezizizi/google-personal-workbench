@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0workbench\start_workbench.ps1" %*
set "wb_exit=%errorlevel%"
if errorlevel 1 pause
exit /b %wb_exit%
