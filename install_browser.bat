@echo off
cd /d "%~dp0"
python -m pip install -r requirements-browser.txt
if errorlevel 1 exit /b 1
python -m playwright install chromium
if errorlevel 1 exit /b 1
echo Browser installed. Run test_access.bat to check one public profile.
pause
