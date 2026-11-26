# SmartRim — Stop RimSage MCP Server
param([string]$PidFile)

$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot

if (-not $PidFile) { $PidFile = $env:RIMSAGE_PID_FILE }
if (-not $PidFile) {
    $candidates = @(
        (Join-Path $repoRoot ".DEV\RimSage\rimsage.pid"),
        (Join-Path $repoRoot "RimSage\rimsage.pid"),
        (Join-Path (Split-Path -Parent $repoRoot) "RimSage\rimsage.pid")
    )
    $PidFile = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $PidFile -or -not (Test-Path -LiteralPath $PidFile)) {
    Write-Host "RimSage PID file not found. Set RIMSAGE_PID_FILE or pass -PidFile." -ForegroundColor Yellow
    exit 0
}
$PidFile = (Resolve-Path -LiteralPath $PidFile).Path
$pidText = ([string](Get-Content -LiteralPath $PidFile -Raw -ErrorAction SilentlyContinue)).Trim()
$processId = 0
if (-not [int]::TryParse($pidText, [ref]$processId) -or $processId -le 0) {
    Write-Host "ERROR: Invalid PID in RimSage PID file: $pidText" -ForegroundColor Red
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    exit 1
}

$process = Get-Process -Id $processId -ErrorAction SilentlyContinue
if (-not $process) {
    Write-Host "RimSage process not found; cleaning up stale PID file" -ForegroundColor Yellow
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    exit 0
}

$record = Get-CimInstance Win32_Process -Filter "ProcessId = $processId" -ErrorAction SilentlyContinue
$commandLine = [string]$record.CommandLine
$isRimSage = $process.ProcessName -eq "rimsage" -or
    $commandLine -match '(?i)(^|[\\/\s"])rimsage([\\/\s"]|$)'
if (-not $isRimSage) {
    Write-Host "ERROR: PID $processId is not a recognizable RimSage process; leaving it running" -ForegroundColor Red
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    exit 1
}

Write-Host "Stopping RimSage (PID $processId)..." -ForegroundColor Cyan
Stop-Process -Id $processId -Force -ErrorAction Stop
$currentText = ([string](Get-Content -LiteralPath $PidFile -Raw -ErrorAction SilentlyContinue)).Trim()
if ($currentText -eq $pidText) { Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue }
Write-Host "RimSage stopped" -ForegroundColor Green
