# Start the SmartRim Dashboard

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

Write-Host "Checking dashboard dependencies..." -ForegroundColor Yellow
& $pythonExe -c "import importlib.util; names=('streamlit', 'pandas', 'plotly', 'smartrim.dashboard'); missing=[n for n in names if importlib.util.find_spec(n) is None]; raise SystemExit('Missing: ' + ', '.join(missing) if missing else 0)" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw 'Dashboard dependencies are missing. Run python -m pip install -e ".[dashboard]".'
}

$dashboardPath = Join-Path $srcDir "smartrim\dashboard.py"
Write-Host "Launching dashboard at http://127.0.0.1:8501" -ForegroundColor Green
& $pythonExe -m streamlit run $dashboardPath --server.address 127.0.0.1 --server.port 8501 @args
exit $LASTEXITCODE
