param(
    [Parameter(Mandatory = $true)]
    [string]$Backup,
    [Parameter(Mandatory = $true)]
    [string]$Target,
    [Parameter(Mandatory = $true)]
    [ValidateSet("RESTORE")]
    [string]$Confirm
)

$backendRoot = Split-Path -Parent $PSScriptRoot
Push-Location $backendRoot
try {
    python manage.py verify_database_backup --backup $Backup
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python manage.py restore_database --backup $Backup --target $Target --confirm $Confirm
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
