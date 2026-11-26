# SmartRim Sidecar — Monitor Watchdog
#
# Restarts the reflex monitor if it dies, so an unattended play session keeps
# recording snapshots, alerts and auto-pauses.
#
# Usage:
#   .\watchdog-monitor.ps1            # run in the foreground (Ctrl+C to stop)
#   .\watchdog-monitor.ps1 -Detached # run in the background
#
# Stops when runtime\control\monitor.watchdog.stop exists, or when the run-end
# marker for the current RUN_ID is written (the run is over, no need to keep polling).
param(
    [switch]$Detached,
    [switch]$PrintRestartSettings,
    [int]$CheckIntervalSeconds = 15
)
$ErrorActionPreference = "Continue"

$root = $PSScriptRoot
Set-Location $root

$controlDir = Join-Path $root "runtime\control"
if (-not (Test-Path $controlDir)) {
    New-Item -ItemType Directory -Force -Path $controlDir | Out-Null
}
$stopFile = Join-Path $controlDir "monitor.watchdog.stop"
$logFile = Join-Path $controlDir "monitor.watchdog.log"

function Write-WatchdogLog([string]$Message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $Message"
    Add-Content -Path $logFile -Value $line
    Write-Host $line
}

function Get-MonitorProcess {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*smartrim.monitor*" -or $_.CommandLine -like "*monitor.py*" }
}

function Get-RestartSettings {
    $active = $null
    $activeFile = Join-Path $controlDir "active.json"
    if (Test-Path $activeFile) {
        try { $active = Get-Content $activeFile -Raw | ConvertFrom-Json } catch { $active = $null }
    }

    $runId = $env:RUN_ID
    if (-not $runId -and $active) { $runId = $active.run_id }
    if (-not $runId) { $runId = "current-run" }

    $observeOnly = $false
    if ($active) {
        # Either signal is sufficient to fail closed; arm=off must never be
        # resumed as adviser-on even if observe_only is missing or false.
        $observeOnly = [bool]$active.observe_only -or $active.arm -eq "off"
    } elseif (Test-Path $activeFile) {
        # A malformed active record is not permission to escalate.
        $observeOnly = $true
    } else {
        $observeOnly = $env:OBSERVE_ONLY -eq "1"
    }

    $kill = "1"
    $dryRun = "1"
    if ($active) {
        $recordedKill = [string]$active.reflex_kill
        $recordedDryRun = [string]$active.reflex_dry_run
        if ($active.arm -eq "reflex" -and $recordedKill -eq "0") { $kill = "0" }
        elseif ($active.arm -eq "reflex" -and [string]::IsNullOrEmpty($recordedKill)) { $kill = "0" }
        if ($recordedDryRun -in @("0", "1")) { $dryRun = $recordedDryRun }
    }

    $monitorArgs = @("-u", "-m", "smartrim.monitor")
    if ($observeOnly) {
        $monitorArgs += "--observe-only"
    } else {
        $monitorArgs += "--advise"
    }

    return @{
        RunId = $runId
        ObserveOnly = $observeOnly
        ReflexKill = $kill
        ReflexDryRun = $dryRun
        Arguments = $monitorArgs
    }
}

if ($PrintRestartSettings) {
    Get-RestartSettings | ConvertTo-Json -Depth 5 -Compress
    exit 0
}

if ($Detached) {
    # Re-launch this script detached so it survives the calling shell.
    $args = "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$($MyInvocation.MyCommand.Path)`""
    Start-Process -FilePath "powershell.exe" -ArgumentList $args -WindowStyle Hidden
    Write-Host "Watchdog started (detached). Log: $logFile" -ForegroundColor Green
    exit 0
}

Remove-Item $stopFile -Force -ErrorAction SilentlyContinue
Write-WatchdogLog "Watchdog started. RUN_ID=$env:RUN_ID"

while ($true) {
    if (Test-Path $stopFile) {
        Write-WatchdogLog "Stop file found. Exiting."
        Remove-Item $stopFile -Force -ErrorAction SilentlyContinue
        break
    }

    $settings = Get-RestartSettings
    $runId = $settings.RunId
    if ($runId -ne "current-run") { $env:RUN_ID = $runId }
    $env:OBSERVE_ONLY = if ($settings.ObserveOnly) { "1" } else { "0" }
    $env:REFLEX_KILL = $settings.ReflexKill
    $env:REFLEX_DRY_RUN = $settings.ReflexDryRun
    $endMarker = Join-Path $root "runtime\$runId\end.json"
    if (Test-Path $endMarker) {
        Write-WatchdogLog "Run-end marker present for $runId. Exiting."
        break
    }

    $procs = Get-MonitorProcess
    if (-not $procs) {
        Write-WatchdogLog ("Monitor not running. Restarting run={0} observe_only={1} arm_kill={2} dry_run={3}" -f `
            $runId, $settings.ObserveOnly, $settings.ReflexKill, $settings.ReflexDryRun)
        $py = Join-Path $root ".venv\Scripts\python.exe"
        if (-not (Test-Path $py)) { $py = "python" }
        $env:PYTHONPATH = Join-Path $root "src"
        Start-Process -FilePath $py `
            -ArgumentList $settings.Arguments `
            -RedirectStandardOutput (Join-Path $controlDir "monitor.log") `
            -RedirectStandardError (Join-Path $controlDir "monitor.err.log") `
            -NoNewWindow | Out-Null
        Start-Sleep -Seconds 5
        $procs = Get-MonitorProcess
        if ($procs) {
            Write-WatchdogLog "Monitor restarted (PID $($procs[0].ProcessId))."
        } else {
            Write-WatchdogLog "Monitor restart FAILED. Will retry."
        }
    }

    Start-Sleep -Seconds $CheckIntervalSeconds
}
