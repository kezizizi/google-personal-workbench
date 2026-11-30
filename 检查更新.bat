@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
    python "%~dp0updater.py" --stage
) else (
    py -3 "%~dp0updater.py" --stage
)
if not errorlevel 1 echo Restart Workbench to apply a staged update.
pause
