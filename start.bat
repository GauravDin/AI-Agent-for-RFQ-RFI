@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
set "RFP_START_EXIT=%ERRORLEVEL%"
if not "%RFP_START_EXIT%"=="0" if "%~1"=="" pause
exit /b %RFP_START_EXIT%
