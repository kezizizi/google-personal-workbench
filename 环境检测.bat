@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0workbench\start_workbench.ps1" -Check %*
set "wb_exit=%errorlevel%"
if "%~1"=="" pause
exit /b %wb_exit%
