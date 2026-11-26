# SmartRim Sidecar — Monitor Watchdog
# Restarts the monitor with the safety mode recorded for the active run.
# Usage: .\watchdog-monitor.ps1 [-Detached] [-CheckIntervalSeconds 15]
param(
    [switch]$Detached,
    [switch]$PrintRestartSettings,
    [ValidateRange(1, 86400)]
    [int]$CheckIntervalSeconds = 15
)

$ErrorActionPreference = "Continue"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot
$controlDir = Join-Path $repoRoot "runtime\control"
New-Item -ItemType Directory -Force -Path $controlDir | Out-Null
$stopFile = Join-Path $controlDir "monitor.watchdog.stop"
$logFile = Join-Path $controlDir "monitor.watchdog.log"
$pidFile = Join-Path $controlDir "monitor.pid"
$activeFile = Join-Path $controlDir "active.json"
$script:LastRestartSettings = $null
if ([string]::IsNullOrWhiteSpace($env:MOD_URL)) {
    $env:MOD_URL = "http://localhost:8788/"
}

function Write-WatchdogLog([string]$Message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $Message"
    Add-Content -LiteralPath $logFile -Value $line -ErrorAction SilentlyContinue
    Write-Host $line
}

function ConvertTo-Flag([object]$Value) {
    if ($Value -is [bool]) { return $Value }
    return [string]$Value -and [string]$Value.ToLowerInvariant() -in @("1", "true", "yes", "on")
}

function Test-RunId([string]$Value) {
    return $Value -and $Value -match '^[A-Za-z0-9][A-Za-z0-9._-]*$' -and
        $Value -notmatch '[. ]$' -and $Value -ne "current-run"
}

function Get-RestartSettings {
    $activeExists = Test-Path -LiteralPath $activeFile
    $active = $null
    $recordMalformed = $false
    if ($activeExists) {
        try {
            $active = Get-Content -LiteralPath $activeFile -Raw | ConvertFrom-Json -ErrorAction Stop
            if ($null -eq $active -or $active -is [array] -or $active -is [string] -or
                -not (Test-RunId ([string]$active.run_id))) {
                $recordMalformed = $true
            }
        } catch {
            $recordMalformed = $true
        }
    }

    if ($recordMalformed) {
        # Never interpret a partial/corrupt active record as permission to arm.
        if ($script:LastRestartSettings) {
            $fallback = $script:LastRestartSettings.Clone()
            $fallback.ObserveOnly = $true
            $fallback.ReflexKill = "1"
            $fallback.ReflexDryRun = "1"
            $fallback.Arguments = @("-u", "-m", "smartrim.monitor", "--observe-only")
            return $fallback
        }
        return @{
            RunId = ""
            ObserveOnly = $true
            ReflexKill = "1"
            ReflexDryRun = "1"
            Arguments = @("-u", "-m", "smartrim.monitor", "--observe-only")
        }
    }

    if ($activeExists) {
        $runId = [string]$active.run_id
        $arm = [string]$active.arm
        $hasObserveFlag = $active.PSObject.Properties.Name -contains "observe_only"
        if ($arm.ToLowerInvariant() -in @("off", "obs", "observe", "observe-only", "observe_only")) {
            $observeOnly = $true
        } elseif ($hasObserveFlag) {
            $observeOnly = ConvertTo-Flag $active.observe_only
        } elseif ($arm.ToLowerInvariant() -in @("on", "adv", "advice", "adviser", "advisor", "reflex")) {
            $observeOnly = $false
        } else {
            $observeOnly = $true
        }

        $kill = "1"
        $dryRun = "1"
        $recordedKill = [string]$active.reflex_kill
        $recordedDryRun = [string]$active.reflex_dry_run
        if ($arm.ToLowerInvariant() -eq "reflex" -and ($recordedKill -eq "0" -or $recordedKill -eq "")) {
            $kill = "0"
        }
        if ($recordedDryRun -in @("0", "1")) { $dryRun = $recordedDryRun }
    } else {
        $runId = [string]$env:RUN_ID
        if (-not (Test-RunId $runId)) { $runId = "" }
        $observeOnly = ConvertTo-Flag $env:OBSERVE_ONLY
        $kill = if ($env:REFLEX_KILL -in @("0", "1")) { $env:REFLEX_KILL } else { "1" }
        $dryRun = if ($env:REFLEX_DRY_RUN -in @("0", "1")) { $env:REFLEX_DRY_RUN } else { "1" }
    }

    $monitorArgs = @("-u", "-m", "smartrim.monitor")
    if ($observeOnly) { $monitorArgs += "--observe-only" } else { $monitorArgs += "--advise" }
    $settings = @{
        RunId = $runId
        ObserveOnly = $observeOnly
        ReflexKill = $kill
        ReflexDryRun = $dryRun
        Arguments = $monitorArgs
    }
    $script:LastRestartSettings = $settings
    return $settings
}

function Resolve-SmartRimPython {
    $configured = $env:SMARTRIM_PYTHON
    if ($configured) {
        if (Test-Path -LiteralPath $configured) { return (Resolve-Path -LiteralPath $configured).Path }
        $command = Get-Command $configured -CommandType Application -ErrorAction SilentlyContinue
        if ($command) { return $command.Source }
        return $null
    }
    foreach ($candidate in @(
        (Join-Path $repoRoot ".venv\Scripts\python.exe"),
        (Join-Path $repoRoot ".venv\bin\python")
    )) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $python = Get-Command python3 -CommandType Application -ErrorAction SilentlyContinue
    if (-not $python) { $python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue }
    if ($python) { return $python.Source }
    return $null
}

function ConvertTo-ProcessArgument([string]$Value) {
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') {
            $backslashes++
        } elseif ($character -eq '"') {
            [void]$builder.Append(('\' * ($backslashes * 2 + 1)))
            [void]$builder.Append('"')
            $backslashes = 0
        } else {
            [void]$builder.Append(('\' * $backslashes))
            [void]$builder.Append($character)
            $backslashes = 0
        }
    }
    [void]$builder.Append(('\' * ($backslashes * 2)))
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Test-MonitorCommandLine([string]$CommandLine) {
    $match = [Regex]::Match($CommandLine, '(^|\s)"?-m"?\s+"?smartrim\.monitor"?(\s|$)')
    if (-not $match.Success) { return $false }
    $prefix = $CommandLine.Substring(0, $match.Index)
    return $prefix -notmatch '(^|\s)"?(-c|-m)"?(\s|$)'
}

function Get-RepoMonitorProcess {
    if (-not (Test-Path -LiteralPath $pidFile)) { return $null }
    $pidText = ([string](Get-Content -LiteralPath $pidFile -Raw -ErrorAction SilentlyContinue)).Trim()
    $processId = 0
    if (-not [int]::TryParse($pidText, [ref]$processId) -or $processId -le 0) {
        Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
        return $null
    }
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
    if (-not $process) {
        Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
        return $null
    }
    $record = Get-CimInstance Win32_Process -Filter "ProcessId = $processId" -ErrorAction SilentlyContinue
    if (-not (Test-MonitorCommandLine $record.CommandLine)) {
        # A live but unrelated process makes this pointer stale, not stoppable.
        Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
        return $null
    }
    return $process
}

if ($PrintRestartSettings) {
    Get-RestartSettings | ConvertTo-Json -Depth 5 -Compress
    exit 0
}

if ($Detached) {
    $scriptPath = $MyInvocation.MyCommand.Path
    $hostPath = (Get-Process -Id $PID).Path
    $detachedArgs = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", (ConvertTo-ProcessArgument $scriptPath),
        "-CheckIntervalSeconds", (ConvertTo-ProcessArgument "$CheckIntervalSeconds")
    )
    try {
        Start-Process -FilePath $hostPath -ArgumentList ($detachedArgs -join " ") -WorkingDirectory $repoRoot -WindowStyle Hidden
        Write-Host "Watchdog started (detached). Log: $logFile" -ForegroundColor Green
        exit 0
    } catch {
        Write-Host "ERROR: Could not start detached watchdog: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
}

Remove-Item -LiteralPath $stopFile -Force -ErrorAction SilentlyContinue
Write-WatchdogLog "Watchdog started. RUN_ID=$env:RUN_ID"

while ($true) {
    if (Test-Path -LiteralPath $stopFile) {
        Write-WatchdogLog "Stop file found. Exiting."
        Remove-Item -LiteralPath $stopFile -Force -ErrorAction SilentlyContinue
        break
    }

    $settings = Get-RestartSettings
    $runId = $settings.RunId
    if ($runId) { $env:RUN_ID = $runId } else { Remove-Item Env:RUN_ID -ErrorAction SilentlyContinue }
    $env:OBSERVE_ONLY = if ($settings.ObserveOnly) { "1" } else { "0" }
    $env:REFLEX_KILL = $settings.ReflexKill
    $env:REFLEX_DRY_RUN = $settings.ReflexDryRun

    if ($runId) {
        $endMarker = Join-Path (Join-Path $repoRoot "runtime") "$runId\end.json"
        if (Test-Path -LiteralPath $endMarker) {
            Write-WatchdogLog "Run-end marker present for $runId. Exiting."
            break
        }
    }

    $monitor = Get-RepoMonitorProcess
    if (-not $monitor) {
        Write-WatchdogLog ("Monitor not running. Restarting run={0} observe_only={1} arm_kill={2} dry_run={3}" -f `
            $(if ($runId) { $runId } else { "<auto>" }), $settings.ObserveOnly, $settings.ReflexKill, $settings.ReflexDryRun)
        $pythonExe = Resolve-SmartRimPython
        if (-not $pythonExe) {
            Write-WatchdogLog "Monitor restart skipped: Python 3.11+ was not found."
        } else {
            $srcDir = Join-Path $repoRoot "src"
            $env:PYTHONPATH = if ($env:PYTHONPATH) { "$srcDir$([IO.Path]::PathSeparator)$env:PYTHONPATH" } else { $srcDir }
            & $pythonExe -c "import smartrim.monitor" 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-WatchdogLog "Monitor restart skipped: SmartRim monitor dependencies are missing."
            } else {
                $quotedArgs = @($settings.Arguments | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join " "
                try {
                    $proc = Start-Process -FilePath $pythonExe -ArgumentList $quotedArgs -WorkingDirectory $repoRoot `
                        -RedirectStandardOutput (Join-Path $controlDir "monitor.log") `
                        -RedirectStandardError (Join-Path $controlDir "monitor.err.log") -WindowStyle Hidden -PassThru
                    Start-Sleep -Seconds 5
                    $proc.Refresh()
                    $record = Get-CimInstance Win32_Process -Filter "ProcessId = $($proc.Id)" -ErrorAction SilentlyContinue
                    if (-not $proc.HasExited -and (Test-MonitorCommandLine $record.CommandLine)) {
                        if (-not (Test-Path -LiteralPath $pidFile)) {
                            Set-Content -LiteralPath $pidFile -Value $proc.Id
                        }
                        Write-WatchdogLog "Monitor restarted (PID $($proc.Id))."
                    } else {
                        Write-WatchdogLog "Monitor restart FAILED. Will retry."
                    }
                } catch {
                    Write-WatchdogLog "Monitor restart FAILED: $($_.Exception.Message). Will retry."
                }
            }
        }
    }

    Start-Sleep -Seconds $CheckIntervalSeconds
}
