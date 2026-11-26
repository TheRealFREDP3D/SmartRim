# SmartRim Sidecar — Installer

$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot

Write-Host "=== SmartRim Installer ===" -ForegroundColor Cyan

# Always resolve the venv and install target relative to this script, not the caller's cwd.
$venvDir = Join-Path $repoRoot ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
if (Test-Path -LiteralPath $venvPython) {
    $pythonExe = $venvPython
} else {
    Write-Host "No project venv found. Creating one..." -ForegroundColor Yellow
    $python = Get-Command python3 -ErrorAction SilentlyContinue
    if (-not $python) { $python = Get-Command python -ErrorAction SilentlyContinue }
    if (-not $python) {
        Write-Host "ERROR: Python not found. Install Python 3.11+ from python.org" -ForegroundColor Red
        exit 1
    }
    & $python.Source -m venv $venvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: Failed to create venv" -ForegroundColor Red
        exit 1
    }
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Write-Host "ERROR: Failed to locate Python in created venv" -ForegroundColor Red
        exit 1
    }
    $pythonExe = $venvPython
    Write-Host "Created virtual environment at .venv" -ForegroundColor Green
}

& $pythonExe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Python 3.11+ is required" -ForegroundColor Red
    exit 1
}
$version = & $pythonExe --version 2>&1
Write-Host "Found: $version"

Write-Host "`nInstalling dependencies..." -ForegroundColor Yellow
$installArguments = @("-m", "pip", "install", "-e", ".[dev]") + @($args)
& $pythonExe @installArguments
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: pip install failed" -ForegroundColor Red
    exit 1
}

$controlDir = Join-Path $repoRoot "runtime\control"
if (-not (Test-Path -LiteralPath $controlDir)) {
    New-Item -ItemType Directory -Force -Path $controlDir | Out-Null
    Write-Host "Created: runtime\control"
}

Write-Host "`n=== Install complete ===" -ForegroundColor Green
Write-Host "Run .\start-monitor.ps1 (Windows) or ./start-monitor.sh (Linux/macOS) to start the reflex monitor"
