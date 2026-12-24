$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

& .\.venv\Scripts\ruff.exe check backend tests
if ($LASTEXITCODE -ne 0) { throw 'Ruff lint failed' }
& .\.venv\Scripts\ruff.exe format --check backend tests
if ($LASTEXITCODE -ne 0) { throw 'Ruff format check failed' }
& .\.venv\Scripts\python.exe -m pytest --cov=backend.app --cov-report=term-missing --cov-fail-under=90
if ($LASTEXITCODE -ne 0) { throw 'Backend tests failed' }

Push-Location frontend
npm run test
$testCode = $LASTEXITCODE
if ($testCode -eq 0) { npm run build }
$buildCode = $LASTEXITCODE
Pop-Location
if ($testCode -ne 0) { throw 'Frontend unit tests failed' }
if ($buildCode -ne 0) { throw 'Frontend build failed' }
Write-Output 'ALL CHECKS PASSED'
