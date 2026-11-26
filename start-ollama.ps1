# SmartRim — Ollama Server Launcher
# Applies conservative defaults and starts `ollama serve` if not already running.

$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot

$ollamaExe = $env:OLLAMA_EXE
if (-not $ollamaExe) {
    $command = Get-Command ollama -CommandType Application -ErrorAction SilentlyContinue
    if ($command) {
        $ollamaExe = $command.Source
    } elseif ($env:LOCALAPPDATA) {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path -LiteralPath $candidate) { $ollamaExe = $candidate }
    }
}
if (-not $ollamaExe -or (-not (Test-Path -LiteralPath $ollamaExe) -and -not (Get-Command $ollamaExe -ErrorAction SilentlyContinue))) {
    throw "ollama was not found. Install it or set OLLAMA_EXE to its executable."
}

function Set-EnvironmentDefault([string]$Name, [string]$Value) {
    if ([string]::IsNullOrEmpty([Environment]::GetEnvironmentVariable($Name))) {
        Set-Item -Path "Env:$Name" -Value $Value
    }
}

# Loopback is the safe default. Existing user settings, including OLLAMA_MODELS,
# are left untouched instead of embedding a machine-specific model directory.
Set-EnvironmentDefault "OLLAMA_HOST" "127.0.0.1:11434"
Set-EnvironmentDefault "OLLAMA_FLASH_ATTENTION" "1"
Set-EnvironmentDefault "OLLAMA_KV_CACHE_TYPE" "q8_0"
Set-EnvironmentDefault "OLLAMA_NUM_PARALLEL" "1"
Set-EnvironmentDefault "OLLAMA_MAX_LOADED_MODELS" "2"
Set-EnvironmentDefault "OLLAMA_KEEP_ALIVE" "30m"
Set-EnvironmentDefault "OLLAMA_NUM_GPU" "999"
Set-EnvironmentDefault "OLLAMA_ORIGINS" "http://127.0.0.1:*"
Set-EnvironmentDefault "OLLAMA_DEBUG" "1"

$ollamaHost = $env:OLLAMA_HOST
$healthUrl = if ($ollamaHost -match '^https?://') { $ollamaHost.TrimEnd('/') } else { "http://$ollamaHost" }
$healthUrl = "$healthUrl/api/version"

$up = $false
try {
    $versionInfo = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 3
    if ($versionInfo.version) { $up = $true }
} catch { $up = $false }

if ($up) {
    Write-Host "Ollama server already running: $($versionInfo.version)" -ForegroundColor Green
} else {
    $controlDir = Join-Path $repoRoot "runtime\control"
    New-Item -ItemType Directory -Force -Path $controlDir | Out-Null
    $outLog = Join-Path $controlDir "ollama-serve.out.log"
    $errLog = Join-Path $controlDir "ollama-serve.err.log"
    Remove-Item -LiteralPath $outLog, $errLog -Force -ErrorAction SilentlyContinue
    Write-Host "Starting Ollama server..." -ForegroundColor Cyan
    $proc = Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WorkingDirectory $repoRoot `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru -WindowStyle Hidden

    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        Start-Sleep -Milliseconds 500
        $proc.Refresh()
        if ($proc.HasExited) {
            $detail = if (Test-Path -LiteralPath $errLog) { Get-Content -LiteralPath $errLog -Raw } else { "" }
            throw "Ollama process exited before ready. stderr:`n$detail"
        }
        try {
            $versionInfo = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
            if ($versionInfo.version) { $up = $true; break }
        } catch { }
    }
    if (-not $up) {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        $detail = if (Test-Path -LiteralPath $errLog) { Get-Content -LiteralPath $errLog -Raw } else { "" }
        throw "Ollama server did not become ready. stderr:`n$detail"
    }
    Write-Host "Ollama server started: $($versionInfo.version)" -ForegroundColor Green
}

Write-Host "Verify with: ollama ps (after a request)"
