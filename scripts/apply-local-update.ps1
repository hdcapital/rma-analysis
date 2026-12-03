param(
    [string]$Target = (Join-Path $env:USERPROFILE 'Downloads\RMA_Local_One_Click\RMA_Local'),
    [switch]$NoRun
)
$ErrorActionPreference = 'Stop'
try {
    if (-not (Test-Path (Join-Path $Target 'RUN_RMA.bat'))) {
        Add-Type -AssemblyName System.Windows.Forms
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = 'Select your existing RMA_Local folder (the one containing RUN_RMA.bat)'
        $dialog.ShowNewFolderButton = $false
        if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { throw 'Update cancelled.' }
        $Target = $dialog.SelectedPath
    }
    if (-not (Test-Path (Join-Path $Target 'RUN_RMA.bat')) -or -not (Test-Path (Join-Path $Target 'config\analysis.json'))) {
        throw 'That is not the existing RMA_Local program folder. Select the folder containing RUN_RMA.bat.'
    }
    $files = @('rma\browser.py', 'rma\profiles.py', 'rma\analyse.py', 'rma\local.py')
    foreach ($relative in $files) {
        if (-not (Test-Path (Join-Path $PSScriptRoot ('payload\' + $relative)))) { throw 'Update files are missing. Extract the entire ZIP before running FIX_AND_RUN.bat.' }
        if (-not (Test-Path (Join-Path $Target $relative))) { throw "Existing program file is missing: $relative" }
    }
    $backup = Join-Path $Target ('.updates\' + (Get-Date -Format 'yyyyMMdd-HHmmss-ffff'))
    foreach ($relative in $files) {
        $saved = Join-Path $backup $relative
        New-Item -ItemType Directory -Force -Path (Split-Path $saved -Parent) | Out-Null
        Copy-Item -LiteralPath (Join-Path $Target $relative) -Destination $saved
    }
    try {
        foreach ($relative in $files) {
            $source = Join-Path $PSScriptRoot ('payload\' + $relative)
            $destination = Join-Path $Target $relative
            Copy-Item -LiteralPath $source -Destination $destination -Force
            if ((Get-FileHash $source).Hash -ne (Get-FileHash $destination).Hash) { throw "Could not verify updated file: $relative" }
        }
    } catch {
        foreach ($relative in $files) {
            Copy-Item -LiteralPath (Join-Path $backup $relative) -Destination (Join-Path $Target $relative) -Force
        }
        throw
    }
    Write-Host 'Update installed. Your browser installation, settings and data have been kept.' -ForegroundColor Green
    if (-not $NoRun) {
        Write-Host 'Starting RateMyAgent. If a verification check appears, complete it in the browser.'
        Set-Location $Target
        & (Join-Path $Target 'RUN_RMA.bat')
        exit $LASTEXITCODE
    }
    exit 0
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
