$backendRoot = Split-Path -Parent $PSScriptRoot
Push-Location $backendRoot
try {
    python manage.py check --deploy --settings=config.settings.production
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python manage.py makemigrations --check --dry-run
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python manage.py spectacular --validate --file openapi-staging.yml
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python -m pytest -q -W error
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
