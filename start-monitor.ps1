# SmartRim Sidecar — Reflex Monitor Launcher
# Adviser on (default): .\start-monitor.ps1
# Adviser off:          .\start-monitor.ps1 -ObserveOnly
# Bypass pre-check:     .\start-monitor.ps1 -Force
param(
    [switch]$ObserveOnly,
    [switch]$Force,
    [string]$McpUrl
)

$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot
$monitorArguments = @($args)

function Resolve-SmartRimPython {
    $configured = $env:SMARTRIM_PYTHON
    if ($configured) {
        if (Test-Path -LiteralPath $configured) { return (Resolve-Path -LiteralPath $configured).Path }
        $command = Get-Command $configured -CommandType Application -ErrorAction SilentlyContinue
        if ($command) { return $command.Source }
        throw "SMARTRIM_PYTHON does not identify a Python executable: $configured"
    }
    foreach ($candidate in @(
        (Join-Path $repoRoot ".venv\Scripts\python.exe"),
        (Join-Path $repoRoot ".venv\bin\python")
    )) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $python = Get-Command python3 -CommandType Application -ErrorAction SilentlyContinue
    if (-not $python) { $python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue }
    if (-not $python) { throw "Python 3.11+ was not found. Run .\install.ps1 first." }
    return $python.Source
}

function ConvertTo-ProcessArgument([string]$Value) {
    # CommandLineToArgvW escaping, including quotes and trailing backslashes.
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
    # A later "-m smartrim.monitor" can be data passed to `python -c`; it is not
    # evidence that this process is the monitor.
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

$controlDir = Join-Path $repoRoot "runtime\control"
New-Item -ItemType Directory -Force -Path $controlDir | Out-Null
$logFile = Join-Path $controlDir "monitor.log"
$errorLogFile = Join-Path $controlDir "monitor.err.log"
$pidFile = Join-Path $controlDir "monitor.pid"
$startupLock = Join-Path $controlDir "monitor.startup.lock"
$lockOwnerFile = Join-Path $startupLock "owner.pid"

if (Test-Path -LiteralPath $logFile) {
    $size = (Get-Item -LiteralPath $logFile).Length
    if ($size -gt 5MB) {
        $archive = Join-Path $controlDir "monitor.$(Get-Date -Format 'yyyyMMdd-HHmmss').log"
        Move-Item -LiteralPath $logFile -Destination $archive -Force
        Write-Host "Rotated oversized log to $archive" -ForegroundColor Yellow
    }
}

$pythonExe = Resolve-SmartRimPython
& $pythonExe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) { throw "Python 3.11+ is required to run SmartRim." }
$srcDir = Join-Path $repoRoot "src"
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$srcDir$([IO.Path]::PathSeparator)$env:PYTHONPATH" } else { $srcDir }
& $pythonExe -c "import smartrim.monitor" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "SmartRim monitor dependencies are missing. Run .\install.ps1 first."
}

$mcpUrlFromEnvironment = -not [string]::IsNullOrWhiteSpace($env:MCP_URL)
if ([string]::IsNullOrWhiteSpace($McpUrl)) {
    $McpUrl = if ($mcpUrlFromEnvironment) { $env:MCP_URL } else { "http://127.0.0.1:8787/" }
}
if ($PSBoundParameters.ContainsKey("McpUrl") -or $mcpUrlFromEnvironment) {
    $uri = [Uri]$McpUrl
    if (-not $uri.IsAbsoluteUri -or $uri.Scheme -notin @("http", "https") -or $uri.UserInfo) {
        throw "MCP_URL must be an absolute HTTP(S) URL without embedded credentials."
    }
    $McpUrl = $uri.AbsoluteUri
    $env:MCP_URL = $McpUrl
}
$preflightTarget = if ($PSBoundParameters.ContainsKey("McpUrl") -or $mcpUrlFromEnvironment) { $McpUrl } else { "" }

foreach ($modeFlag in @("--observe-only", "--advise")) {
    if ($monitorArguments -contains $modeFlag) {
        throw "Use -ObserveOnly to select monitor mode; do not pass $modeFlag as a forwarded argument."
    }
}

function Move-StaleStartupLock {
    if (-not (Test-Path -LiteralPath $startupLock -PathType Container)) { return $false }
    $ownerText = [string](Get-Content -LiteralPath $lockOwnerFile -Raw -ErrorAction SilentlyContinue)
    $ownerPid = 0
    if ([int]::TryParse($ownerText.Trim(), [ref]$ownerPid) -and $ownerPid -gt 0) {
        if (Get-Process -Id $ownerPid -ErrorAction SilentlyContinue) { return $false }
    }
    $age = ((Get-Date).ToUniversalTime() - (Get-Item -LiteralPath $startupLock).CreationTimeUtc).TotalSeconds
    if ($age -lt 30) { return $false }
    # Rename first so two launchers cannot both delete a newly acquired lock.
    $quarantine = "$startupLock.stale.$PID.$([Guid]::NewGuid().ToString('N'))"
    try {
        Move-Item -LiteralPath $startupLock -Destination $quarantine -ErrorAction Stop
        Remove-Item -LiteralPath $quarantine -Recurse -Force -ErrorAction SilentlyContinue
        return $true
    } catch {
        return $false
    }
}

$startupLockAcquired = $false
try {
    New-Item -ItemType Directory -Path $startupLock -ErrorAction Stop | Out-Null
    Set-Content -LiteralPath $lockOwnerFile -Value $PID -ErrorAction Stop
    $startupLockAcquired = $true
} catch {
    if (Move-StaleStartupLock) {
        try {
            New-Item -ItemType Directory -Path $startupLock -ErrorAction Stop | Out-Null
            Set-Content -LiteralPath $lockOwnerFile -Value $PID -ErrorAction Stop
            $startupLockAcquired = $true
        } catch { }
    }
    if (-not $startupLockAcquired) {
        Write-Host "Another startup is in progress, or the startup lock is not stale yet." -ForegroundColor Yellow
        Write-Host "Lock: $startupLock" -ForegroundColor Yellow
        exit 1
    }
}

try {
    if (Test-Path -LiteralPath $pidFile) {
        $oldPidText = ([string](Get-Content -LiteralPath $pidFile -Raw -ErrorAction SilentlyContinue)).Trim()
        $oldPid = 0
        if ([int]::TryParse($oldPidText, [ref]$oldPid) -and $oldPid -gt 0) {
            if (Get-VerifiedMonitorProcess $oldPid) {
                Write-Host "Monitor is already running (PID $oldPid)" -ForegroundColor Yellow
                Write-Host "View log: $logFile"
                exit 0
            }
        }
        # Empty, malformed, dead, and reused-by-another-process PID files are stale.
        Remove-PidFileIfMatches $oldPidText
    }

    Write-Host "Checking MCP connectivity... " -NoNewline
    $preflightCode = @'
import sys
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from smartrim import config
url = sys.argv[1] or config.MCP_URL
parts = urlsplit(url)
if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
    raise SystemExit("MCP_URL must be an absolute HTTP(S) URL without embedded credentials")
payload = b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
request = Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
try:
    with build_opener(ProxyHandler({})).open(request, timeout=2) as response:
        response.read(1024)
except Exception as exc:
    print(f"MCP endpoint {url} is unreachable: {exc}", file=sys.stderr)
    raise SystemExit(1)
'@
    & $pythonExe -c $preflightCode $preflightTarget 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[OFFLINE]" -ForegroundColor Red
        Write-Host ""
        Write-Host "RimWorld MCP Server Not Reachable" -ForegroundColor Red
        Write-Host "Ensure RimWorld is running, the RimMolt mod is active on port 8787, and a colony is loaded." -ForegroundColor Gray
        if (-not $Force) {
            $continue = Read-Host "Start monitor anyway (it will retry every 30s)? (y/N)"
            if ($continue -notmatch '^[Yy]$') {
                Write-Host "Startup aborted. Start RimWorld and try again." -ForegroundColor Yellow
                exit 1
            }
        } else {
            Write-Host "[-Force specified: proceeding with monitor startup]" -ForegroundColor DarkYellow
        }
    } else {
        Write-Host "[OK]" -ForegroundColor Green
    }

    $pyArgs = @("-u", "-m", "smartrim.monitor")
    if ($ObserveOnly) {
        $env:OBSERVE_ONLY = "1"
        $pyArgs += "--observe-only"
        Write-Host "Starting reflex monitor (adviser OFF: observe only, no pause, no advice)..." -ForegroundColor Cyan
    } else {
        $env:OBSERVE_ONLY = "0"
        Write-Host "Starting reflex monitor (adviser ON)..." -ForegroundColor Cyan
    }
    if ($monitorArguments) { $pyArgs += $monitorArguments }
    $quotedArgs = @($pyArgs | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join " "
    $proc = Start-Process -FilePath $pythonExe -ArgumentList $quotedArgs -WorkingDirectory $repoRoot `
        -RedirectStandardOutput $logFile -RedirectStandardError $errorLogFile -WindowStyle Hidden -PassThru
    $childPid = $proc.Id

    Start-Sleep -Milliseconds 750
    $proc.Refresh()
    if ($proc.HasExited) {
        $detail = if (Test-Path -LiteralPath $errorLogFile) { (Get-Content -LiteralPath $errorLogFile -Raw -ErrorAction SilentlyContinue) } else { "" }
        Write-Host "ERROR: Monitor failed to start (exited immediately)." -ForegroundColor Red
        if ($detail) { Write-Host $detail.Trim() -ForegroundColor Red }
        Remove-PidFileIfMatches "$childPid"
        exit 1
    }

    # The Python process is the monitor itself. Seed the pointer only if the module
    # has not written it yet; never overwrite another process's pointer.
    if (-not (Test-Path -LiteralPath $pidFile)) {
        $tempPidFile = "$pidFile.$PID.tmp"
        Set-Content -LiteralPath $tempPidFile -Value $childPid
        Move-Item -LiteralPath $tempPidFile -Destination $pidFile -Force
    }

    Write-Host "Monitor started (PID $childPid). Runtime: runtime\<run-id>" -ForegroundColor Green
    Write-Host "Log: $logFile"
    Write-Host "Stop with: .\stop-monitor.ps1 (Windows) or ./stop-monitor.sh (Linux/macOS)"
} finally {
    if ($startupLockAcquired) {
        $owner = (Get-Content -LiteralPath $lockOwnerFile -Raw -ErrorAction SilentlyContinue)
        if ($owner -and $owner.Trim() -eq "$PID") {
            Remove-Item -LiteralPath $startupLock -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
