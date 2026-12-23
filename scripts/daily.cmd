@echo off
rem Daily run for the Windows Task Scheduler. Output goes to data\daily.log.
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
echo === %date% %time% >> data\daily.log
".venv\Scripts\elliott.exe" daily >> data\daily.log 2>&1
exit /b %errorlevel%
