$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$redisRoot = Join-Path $projectRoot '.local-tools\redis'
$redisBinary = Join-Path $redisRoot 'runtime\Memurai\memurai.exe'
$redisCli = Join-Path $redisRoot 'runtime\Memurai\memurai-cli.exe'
if (-not (Test-Path -LiteralPath $redisBinary)) {
    throw 'Install the official signed Memurai runtime under .local-tools/redis, or use backend/compose.redis.yml.'
}
$existing = Get-NetTCPConnection -LocalPort 6379 -State Listen -ErrorAction SilentlyContinue
if ($existing) {
    & $redisCli -h 127.0.0.1 ping
    exit $LASTEXITCODE
}
Start-Process -FilePath $redisBinary -ArgumentList '--bind','127.0.0.1','--port','6379','--protected-mode','yes','--save','""','--appendonly','no','--maxmemory','256mb','--maxmemory-policy','noeviction' -WorkingDirectory (Split-Path -Parent $redisBinary) -WindowStyle Hidden -RedirectStandardOutput (Join-Path $redisRoot 'redis.log') -RedirectStandardError (Join-Path $redisRoot 'redis.error.log')
Write-Output 'Started workspace-local Redis-compatible development server on localhost:6379.'
