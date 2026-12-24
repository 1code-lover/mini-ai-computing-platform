param(
    [int]$Port = 8000,
    [switch]$Reload
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    uv venv --python 3.12 .venv
    uv sync --python .venv\Scripts\python.exe
}
if (-not (Test-Path 'frontend\dist\index.html')) {
    Push-Location frontend
    npm install
    npm run build
    Pop-Location
}
$argsList = @('-m', 'uvicorn', 'backend.app.main:app', '--host', '0.0.0.0', '--port', "$Port")
if ($Reload) { $argsList += '--reload' }
& .\.venv\Scripts\python.exe @argsList
