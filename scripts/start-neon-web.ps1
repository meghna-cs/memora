#Requires -Version 7.4
[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)] [int]$LocalPort = 8444,
    [string]$Image = 'memora-local-neon',
    [ValidatePattern('^memora-tls-smoke-[a-f0-9]{10}$')]
    [string]$RunName = 'memora-tls-smoke-c15c80cdbe'
)

$ErrorActionPreference = 'Stop'
# The bootstrap and readiness probes can return nonzero while startup is in progress.
$PSNativeCommandUseErrorActionPreference = $false
. (Join-Path $PSScriptRoot 'neon-local-config.ps1')
$settings = Read-MemoraNeonSettings @('MEMORA_WEB_DATABASE_URL', 'MEMORA_AUTO_DATABASE_HOST',
                                    'MEMORA_AUTO_DATABASE_NAME', 'MEMORA_AUTO_DATABASE_ID', 'MEMORA_MANAGED_GENIFFY_BINDING')
Assert-MemoraNeonUrl $settings.MEMORA_WEB_DATABASE_URL $settings.MEMORA_AUTO_DATABASE_HOST $settings.MEMORA_AUTO_DATABASE_NAME 'memora_web'
$binding = ([guid]$settings.MEMORA_MANAGED_GENIFFY_BINDING).ToString('D')
$databaseId = ([guid]$settings.MEMORA_AUTO_DATABASE_ID).ToString('D')
$container = 'memora-neon-web'
$bootstrap = @'
import json, os, sys

from sqlalchemy import text

from backend.app.database import create_database_engine, initialize_database

pipe = '/run/memora-key/bootstrap'
try:
    os.mkfifo(pipe, 0o600)
    with open(pipe) as stream:
        settings = json.load(stream)
    os.unlink(pipe)
    if set(settings) != {'DATABASE_URL', 'MEMORA_PROJECT_STORE_KEY', 'MEMORA_MCP_SIGNING_KEY'}:
        raise ValueError()
    engine = create_database_engine(settings['DATABASE_URL'])
    try:
        with engine.connect() as connection:
            result = connection.execute(text('''
                SELECT current_database(), session_user, current_user,
                       shobj_description(d.oid, 'pg_database'), pg_has_role(d.datdba, 'MEMBER')
                FROM pg_database d WHERE d.datname = current_database()
            ''')).one()
            if not connection.connection.driver_connection.pgconn.ssl_in_use or tuple(result) != (
                os.environ['MEMORA_NEON_DATABASE_NAME'], 'memora_web', 'memora_web',
                'memora:auto:' + os.environ['MEMORA_NEON_DATABASE_ID'], False,
            ):
                raise ValueError()
        initialize_database(engine, require_revision=True)
    finally:
        engine.dispose()
    os.environ.update(settings)
except Exception:
    sys.exit('Could not verify the private web configuration and approved database identity.')

print('Verified the approved Neon database marker, restricted web login and current schema over TLS.', flush=True)
os.execvp('uvicorn', ['uvicorn', 'backend.app.main:app', '--host', '0.0.0.0', '--port', '8443',
                      '--ssl-certfile', '/smoke-tls/web.crt', '--ssl-keyfile', '/smoke-tls/web.key', '--no-access-log'])
'@
$started = $false
try {
    $payload = @{
        DATABASE_URL = $settings.MEMORA_WEB_DATABASE_URL
        MEMORA_PROJECT_STORE_KEY = Read-MemoraProtectedKey $RunName 'project-store-key'
        MEMORA_MCP_SIGNING_KEY = Read-MemoraProtectedKey $RunName 'mcp-signing-key'
    } | ConvertTo-Json -Compress
    docker run --rm -d --pull=never --name $container `
        -p "127.0.0.1:${LocalPort}:8443" --mount "type=volume,source=$RunName-tls,target=/smoke-tls,readonly" `
        --tmpfs '/run/memora-key:rw,noexec,nosuid,nodev,mode=0700,uid=10001' `
        -e "FRONTEND_ORIGIN=https://127.0.0.1:$LocalPort" -e "MEMORA_MANAGED_GENIFFY_BINDING=$binding" `
        -e "MEMORA_NEON_DATABASE_NAME=$($settings.MEMORA_AUTO_DATABASE_NAME)" -e "MEMORA_NEON_DATABASE_ID=$databaseId" `
        -e SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt `
        -e MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted $Image python -B -c ($bootstrap -replace '\r\n', "`n") | Out-Null
    if ($LASTEXITCODE) { throw 'Could not start the Neon web container.' }
    $started = $true
    foreach ($attempt in 1..40) {
        docker exec $container test -p /run/memora-key/bootstrap 2>$null
        if (!$LASTEXITCODE) { break }
        Start-Sleep -Milliseconds 250
    }
    if ($LASTEXITCODE) { throw 'The web bootstrap pipe did not become available.' }
    $payload | docker exec -i $container sh -ec 'tr -d "\r" > /run/memora-key/bootstrap'
    if ($LASTEXITCODE) { throw 'Could not deliver private configuration to the web container.' }

    $ready = 'import ssl, urllib.request; context=ssl.create_default_context(cafile="/smoke-tls/ca.crt"); request=urllib.request.urlopen("https://127.0.0.1:8443/api/ready", context=context, timeout=3); assert request.status == 200'
    foreach ($attempt in 1..30) {
        docker exec $container python -B -c $ready 2>$null
        if (!$LASTEXITCODE) {
            Write-Host "Neon web is ready at https://127.0.0.1:$LocalPort."
            return
        }
        Start-Sleep -Milliseconds 500
    }
    throw 'Neon web readiness did not pass.'
} catch {
    if ($started) { docker stop $container 2>$null | Out-Null }
    throw
} finally {
    $payload = $null
    $settings.Clear()
}
