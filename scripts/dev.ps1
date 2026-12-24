param(
    [int]$Port = 8000,
    [string]$BindHost = '127.0.0.1',
    [switch]$Reload
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    uv venv --python 3.12 .venv
    if ($LASTEXITCODE -ne 0) { throw 'uv venv failed' }
    uv sync --python .venv\Scripts\python.exe
    if ($LASTEXITCODE -ne 0) { throw 'uv sync failed' }
}
Push-Location frontend
try {
    if (-not (Test-Path 'node_modules')) {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
}
finally {
    Pop-Location
}
$argsList = @('-m', 'uvicorn', 'backend.app.main:app', '--host', $BindHost, '--port', "$Port")
if ($Reload) { $argsList += '--reload' }
& .\.venv\Scripts\python.exe @argsList
