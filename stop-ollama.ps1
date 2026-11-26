# Stop the Ollama server process.
$ErrorActionPreference = "Stop"
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot

$processes = @(Get-Process -Name "ollama" -ErrorAction SilentlyContinue)
if ($processes.Count -gt 0) {
    $processes | Stop-Process -Force -ErrorAction Stop
    Write-Host "Stopped Ollama server (PID: $($processes.Id -join ', '))" -ForegroundColor Green
} else {
    Write-Host "No Ollama server process running" -ForegroundColor Yellow
}
