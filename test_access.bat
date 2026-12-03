@echo off
REM Run install_browser.bat once first. This probe needs no sitemap inventory.
cd /d "%~dp0"
python -m rma.browser https://www.ratemyagent.com.au/real-estate-agent/jacob-hosking-dc601/sales/overview --headed
if errorlevel 1 (echo Browser check did not collect a verified profile. See diagnostics.) else (echo ACCESS OK - browser loaded and parsed the public profile.)
pause
