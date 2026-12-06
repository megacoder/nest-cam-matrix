param(
    [string]$Network = "",
    [switch]$Demo,
    [switch]$AutoScan
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Creating Python virtual environment and installing dependencies..."
    uv venv .venv
    uv pip install --python $venvPython -r requirements.txt
}

$argsList = @("run.py")
if ($Network) { $argsList += @("--network", $Network) }
if ($Demo) { $argsList += "--demo" }
if ($AutoScan) { $argsList += "--auto-scan" }

& $venvPython @argsList
