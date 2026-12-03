@echo off
setlocal
cd /d "%~dp0"
title RateMyAgent Update
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0apply-local-update.ps1"
set "RMA_UPDATE_EXIT=%ERRORLEVEL%"
if not "%RMA_UPDATE_EXIT%"=="0" pause
exit /b %RMA_UPDATE_EXIT%
