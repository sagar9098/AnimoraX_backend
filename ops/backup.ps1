param(
    [Parameter(Mandatory = $true)]
    [string]$Output
)

$backendRoot = Split-Path -Parent $PSScriptRoot
Push-Location $backendRoot
try {
    python manage.py backup_database --output $Output
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python manage.py verify_database_backup --backup $Output
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
