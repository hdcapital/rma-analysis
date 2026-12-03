@echo off
REM Takes a snapshot of RateMyAgent sitemaps into the data folder.
cd /d "%~dp0"
set RMA_SKIP_PROPERTIES=1
python -m rma.sitemaps
echo.
echo Finished. Results are in the data\sitemaps folder.
pause
