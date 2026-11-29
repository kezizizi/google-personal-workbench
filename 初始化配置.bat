@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul && (py -3 "%~dp0setup.py" %* & exit /b)
python "%~dp0setup.py" %*
if errorlevel 1 pause
