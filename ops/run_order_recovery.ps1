$ErrorActionPreference = 'Stop'
$backendRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $backendRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Install backend dependencies in .venv first.' }
Push-Location -LiteralPath $backendRoot
try {
    & $pythonPath manage.py run_order_recovery_worker --interval 5 --limit 100
    exit $LASTEXITCODE
} finally { Pop-Location }
