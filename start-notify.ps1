# Start the SmartRim Desktop Notifier

$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot

$pythonExe = $env:SMARTRIM_PYTHON
if (-not $pythonExe) {
    $venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        $pythonExe = $venvPython
    } else {
        $python = Get-Command python3 -ErrorAction SilentlyContinue
        if (-not $python) { $python = Get-Command python -ErrorAction SilentlyContinue }
        if (-not $python) {
            throw "Python 3.11+ was not found. Run .\install.ps1 first."
        }
        $pythonExe = $python.Source
    }
}
if (-not (Test-Path -LiteralPath $pythonExe) -and -not (Get-Command $pythonExe -ErrorAction SilentlyContinue)) {
    throw "SMARTRIM_PYTHON does not identify a Python executable: $pythonExe"
}

$srcDir = Join-Path $repoRoot "src"
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$srcDir$([IO.Path]::PathSeparator)$env:PYTHONPATH" } else { $srcDir }

& $pythonExe -c "import smartrim.notify" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "SmartRim core dependencies are missing. Run .\install.ps1 first."
}

Write-Host "Starting SmartRim Notifier..." -ForegroundColor Green
& $pythonExe -m smartrim.notify @args
exit $LASTEXITCODE
