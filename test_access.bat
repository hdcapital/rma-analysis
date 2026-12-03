@echo off
REM Checks whether RateMyAgent lets our crawler in (fetches 5 profile pages).
REM Run run_sitemaps.bat once first.
cd /d "%~dp0"
python -m rma.profiles --limit 5 --types agent
if errorlevel 3 (echo. & echo NOT ALLOWLISTED YET - see message above.) else (echo. & echo ACCESS OK - profile pages were collected.)
pause
