@echo off
setlocal
cd /d "%~dp0"
title RateMyAgent Research
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-local.ps1" %*
set "RMA_EXIT=%ERRORLEVEL%"
if "%RMA_NO_PAUSE%"=="1" exit /b %RMA_EXIT%
echo.
if not "%RMA_EXIT%"=="0" echo The run did not finish successfully. See the message above and the logs folder.
pause
exit /b %RMA_EXIT%
