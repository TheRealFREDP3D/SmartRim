# SmartRim Sidecar — Stop Reflex Monitor

$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot
$pidFile = Join-Path $repoRoot "runtime\control\monitor.pid"

function Test-MonitorCommandLine([string]$CommandLine) {
    $match = [Regex]::Match($CommandLine, '(^|\s)"?-m"?\s+"?smartrim\.monitor"?(\s|$)')
    if (-not $match.Success) { return $false }
    $prefix = $CommandLine.Substring(0, $match.Index)
    return $prefix -notmatch '(^|\s)"?(-c|-m)"?(\s|$)'
}

function Get-VerifiedMonitorProcess([int]$ProcessId) {
    $process = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $process) { return $null }
    $record = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not (Test-MonitorCommandLine $record.CommandLine)) { return $null }
    return $process
}

function Remove-PidFileIfMatches([string]$ExpectedPid) {
    if (-not (Test-Path -LiteralPath $pidFile)) { return }
    $current = ([string](Get-Content -LiteralPath $pidFile -Raw -ErrorAction SilentlyContinue)).Trim()
    if ($current -eq $ExpectedPid) { Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue }
}

if (-not (Test-Path -LiteralPath $pidFile)) {
    Write-Host "Monitor is not running (no PID file)" -ForegroundColor Yellow
    exit 0
}

$monitorPidText = ([string](Get-Content -LiteralPath $pidFile -Raw -ErrorAction SilentlyContinue)).Trim()
if ($monitorPidText -eq "") {
    Write-Host "Monitor is not running (empty PID file)" -ForegroundColor Yellow
    Remove-PidFileIfMatches ""
    exit 0
}
$monitorPid = 0
if (-not [int]::TryParse($monitorPidText, [ref]$monitorPid) -or $monitorPid -le 0) {
    Write-Host "ERROR: Invalid PID in PID file: $monitorPidText" -ForegroundColor Red
    Remove-PidFileIfMatches $monitorPidText
    exit 1
}

$process = Get-VerifiedMonitorProcess $monitorPid
if (-not $process) {
    if (Get-Process -Id $monitorPid -ErrorAction SilentlyContinue) {
        Write-Host "ERROR: PID $monitorPid exists but is not a SmartRim monitor; leaving it running" -ForegroundColor Red
        Remove-PidFileIfMatches $monitorPidText
        exit 1
    }
    Write-Host "Monitor is not running (stale PID file)" -ForegroundColor Yellow
    Remove-PidFileIfMatches $monitorPidText
    exit 0
}

Write-Host "Stopping monitor (PID $monitorPid)..." -ForegroundColor Cyan
Stop-Process -Id $monitorPid -ErrorAction Stop
for ($attempt = 0; $attempt -lt 20 -and (Get-Process -Id $monitorPid -ErrorAction SilentlyContinue); $attempt++) {
    Start-Sleep -Milliseconds 250
}
if (Get-Process -Id $monitorPid -ErrorAction SilentlyContinue) {
    # Re-check identity before force-killing in case the original PID was reused.
    if (-not (Get-VerifiedMonitorProcess $monitorPid)) {
        Write-Host "ERROR: PID $monitorPid no longer identifies the monitor; leaving it running" -ForegroundColor Red
        exit 1
    }
    Stop-Process -Id $monitorPid -Force -ErrorAction SilentlyContinue
}
Remove-PidFileIfMatches $monitorPidText
Write-Host "Monitor stopped" -ForegroundColor Green
