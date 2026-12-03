param([switch]$SelfTest)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force -Path 'logs' | Out-Null
$log = Join-Path (Get-Location) ('logs\setup-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.txt')
Start-Transcript -Path $log | Out-Null
$code = 1
function Find-Python {
    $candidates = @()
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        try {
            $p = & $py.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0) { $candidates += $p }
        } catch { }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*\WindowsApps\*') { $candidates += $cmd.Source }
    $candidates += @(Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
    foreach ($p in $candidates) {
        if (Test-Path $p) {
            & $p -c "import sys; sys.exit(0 if (3,12) <= sys.version_info[:2] < (3,15) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { return $p }
        }
    }
    return $null
}
try {
    Write-Host 'RateMyAgent - automatic local setup and collection' -ForegroundColor Cyan
    Write-Host 'First run downloads Python if needed, plus Chromium. Keep this window open.'
    $venv = Join-Path (Get-Location) '.venv\Scripts\python.exe'
    if (-not (Test-Path $venv)) {
        $python = Find-Python
        if (-not $python) {
            if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
                throw 'Python 3.12-3.14 and Windows App Installer are missing. Install Python from https://www.python.org/downloads/windows/ then double-click RUN_RMA.bat again.'
            }
            Write-Host 'Installing Python for your Windows account...'
            & winget.exe install --id Python.Python.3.13 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity
            if ($LASTEXITCODE -ne 0) { throw 'Python installation failed. See the setup log.' }
            $python = Find-Python
            if (-not $python) { throw 'Python was installed but could not be located. Close this window and run RUN_RMA.bat again.' }
        }
        & $python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python environment.' }
    }
    $env:PYTHONUTF8 = '1'
    $env:PYTHONUNBUFFERED = '1'
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.browsers'
    & $venv -m pip install --disable-pip-version-check -r requirements-browser.txt
    if ($LASTEXITCODE -ne 0) { throw 'Browser package installation failed. Check your internet connection and retry.' }
    & $venv -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw 'Chromium download failed. Check your internet connection and retry.' }
    if ($SelfTest) {
        $env:RMA_BROWSER_TESTS = '1'
        & $venv -m unittest discover -s tests -v
    } else {
        & $venv -m rma.local
    }
    $code = $LASTEXITCODE
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host "Setup log: $log"
} finally {
    Stop-Transcript | Out-Null
}
exit $code
