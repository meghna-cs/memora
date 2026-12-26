# Run from a Windows Docker Desktop workstation with both images cached locally.
param(
    [switch]$RenderProbe,
    [switch]$ProjectMemoryRollback,
    [switch]$ServeLocal,
    [switch]$UseLocalMemorySettings,
    [string]$Image,
    [string]$ExpectedRevision,
    [string]$StartingRevision
)

$ErrorActionPreference = 'Stop'
if (($ServeLocal -and ($RenderProbe -or $ProjectMemoryRollback)) -or
    ($UseLocalMemorySettings -and -not $ServeLocal) -or
    ($ProjectMemoryRollback -and ($RenderProbe -or $Image))) {
    throw 'Choose one smoke or local serving mode. Local memory settings require -ServeLocal.'
}
if ($ServeLocal -and (-not $Image -or -not $ExpectedRevision)) {
    throw 'Local serving requires an explicit cached -Image and -ExpectedRevision.'
}
$run = 'memora-tls-smoke-' + [guid]::NewGuid().ToString('N').Substring(0, 10)
$network = "$run-net"
$tls = "$run-tls"
$pg = "$run-pg"
$web = "$run-web"
$dockerConfig = Join-Path ([IO.Path]::GetTempPath()) "$run-docker-config"
$dockerArgs = @('--config', $dockerConfig, '--host', 'npipe:////./pipe/docker_engine')
$mount = "type=volume,source=$tls,target=/smoke-tls"
$dsn = 'postgresql://memora_smoke@memora-smoke-pg/memora_smoke?sslmode=verify-full&sslrootcert=/smoke-tls/ca.crt&sslcert=/smoke-tls/client.crt&sslkey=/smoke-tls/client.key'
$environment = @('-e', 'MEMORA_LOAD_DOTENV=0', '-e', 'MEMORA_PROFILE=service',
    '-e', 'MEMORA_WEB_DIST=/app/web', '-e', 'FRONTEND_ORIGIN=https://127.0.0.1:8443',
    '-e', "DATABASE_URL=$dsn")
$webEnvironment = $environment
if (-not $Image) { $Image = if ($ProjectMemoryRollback) {
    'memora-rollback-0008-local'
} elseif ($RenderProbe) {
    'memora-pilot:5eb95e9'
} else {
    'memora-pilot'
} }
if ($RenderProbe -and -not $ExpectedRevision) {
    $ExpectedRevision = '0008_project_memory_access'
}
if ($RenderProbe -or $ProjectMemoryRollback) {
    $webEnvironment = $environment -replace 'FRONTEND_ORIGIN=https://127.0.0.1:8443', 'FRONTEND_ORIGIN=https://memora-smoke.test'
}
if ($ProjectMemoryRollback) {
    $webDsn = $dsn.Replace('://memora_smoke@', '://memora_rollback_web@').Replace('/client.', '/rollback-web.')
    $webEnvironment = $webEnvironment -replace '^DATABASE_URL=.*$', "DATABASE_URL=$webDsn"
}

function Invoke-SmokeDocker {
    docker @dockerArgs @args
    if ($LASTEXITCODE -ne 0) { throw "Local Docker smoke command failed (exit $LASTEXITCODE)." }
}

$localSettings = @()
if ($ServeLocal) {
    $localSettings = @('-e', 'MEMORA_WORKSPACE_MEMORY_STORE=render-env')
    if ($UseLocalMemorySettings) {
        $path = Join-Path (Split-Path -Parent $PSScriptRoot) '.env.local'
        $file = Get-Item -LiteralPath $path -Force
        if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Local memory settings must be a regular .env.local file.'
        }
        $seen = @{}
        foreach ($line in [IO.File]::ReadLines($file.FullName)) {
            if ($line -match '^\s*(#.*)?$') { continue }
            if ($line -cnotmatch '^(MEMORA_WORKSPACE_MEMORY_STORE|MEMORA_PROJECT_STORE_KEY|MEMORA_MCP_SIGNING_KEY|MEMORA_PROJECT_KEY_[0-9A-F]{32})=([a-zA-Z0-9_=-]*)$') {
                throw 'Unexpected setting or value format in .env.local. Use only plain local memory assignments.'
            }
            $name = $Matches[1]
            if ($seen.ContainsKey($name)) { throw 'Duplicate setting in .env.local.' }
            $seen[$name] = $Matches[2]
            if ($name -clike 'MEMORA_PROJECT_KEY_*' -and
                $seen[$name] -cnotmatch '^gnf_live_[A-Za-z0-9_-]{1,240}$') {
                throw 'Replace or comment out the local project credential placeholder.'
            }
        }
        if ($seen['MEMORA_WORKSPACE_MEMORY_STORE'] -cnotin @('render-env', 'postgres-encrypted')) {
            throw 'Select render-env or postgres-encrypted in .env.local.'
        }
        if ($seen['MEMORA_WORKSPACE_MEMORY_STORE'] -eq 'postgres-encrypted' -and
            $seen['MEMORA_PROJECT_STORE_KEY'] -cnotmatch '^[A-Za-z0-9_-]{43}=?$') {
            throw 'Configure a dedicated local project-store key before enabling encrypted storage.'
        }
        if ($seen['MEMORA_MCP_SIGNING_KEY'] -and
            $seen['MEMORA_MCP_SIGNING_KEY'] -cnotmatch '^[A-Za-z0-9_-]{43,128}$') {
            throw 'Configure a dedicated local MCP signing key or leave that setting blank.'
        }
        $localSettings = @('--env-file', $file.FullName)
    }
}

$createdNetwork = $createdVolume = $createdPg = $createdWeb = $false
try {
    Invoke-SmokeDocker image inspect --format '{{.Id}}' postgres:16 $Image
    if ($ServeLocal) {
        Invoke-SmokeDocker network create $network | Out-Null
    } else {
        Invoke-SmokeDocker network create --internal $network | Out-Null
    }
    $createdNetwork = $true
    Invoke-SmokeDocker volume create $tls | Out-Null
    $createdVolume = $true

    $certificates = @'
umask 077
t=/smoke-tls
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=MEMORA-disposable-smoke-CA \
  -keyout /tmp/ca.key -out "$t/ca.crt"
issue() {
  name=$1
  subject=$2
  extensions=$3
  openssl req -newkey rsa:2048 -nodes -subj "/CN=$subject" -keyout "$t/$name.key" -out "/tmp/$name.csr"
  printf '%s\n' "$extensions" > "/tmp/$name.ext"
  openssl x509 -req -in "/tmp/$name.csr" -CA "$t/ca.crt" -CAkey /tmp/ca.key -CAcreateserial \
    -days 1 -extfile "/tmp/$name.ext" -out "$t/$name.crt"
}
issue postgres memora-smoke-pg 'subjectAltName=DNS:memora-smoke-pg
extendedKeyUsage=serverAuth'
issue web 127.0.0.1 'subjectAltName=IP:127.0.0.1
extendedKeyUsage=serverAuth'
issue client memora_smoke 'extendedKeyUsage=clientAuth'
issue rollback-web memora_rollback_web 'extendedKeyUsage=clientAuth'
printf '%s\n' 'local all all trust' 'hostssl memora_smoke memora_smoke,memora_rollback_web all cert' > "$t/pg_hba.conf"
chmod 644 "$t"/*.crt "$t/pg_hba.conf"
chown postgres "$t/postgres.key"
chown 10001 "$t/web.key" "$t/client.key" "$t/rollback-web.key"
'@
    $certificates | docker @dockerArgs run --rm -i --pull=never --network none --user 0:0 --mount $mount --entrypoint sh postgres:16 -c "tr -d '\r' | sh -eu"
    if ($LASTEXITCODE -ne 0) { throw 'Disposable TLS setup failed.' }

    # The image uses this flag to bootstrap without a password. The server uses
    # the separate HBA file above and requires a matching certificate for TCP.
    Invoke-SmokeDocker run -d --pull=never --name $pg --network $network --network-alias memora-smoke-pg `
        --tmpfs /var/lib/postgresql/data --mount "$mount,readonly" `
        -e POSTGRES_USER=memora_smoke -e POSTGRES_DB=memora_smoke -e POSTGRES_HOST_AUTH_METHOD=trust `
        postgres:16 -c 'listen_addresses=*' -c ssl=on -c ssl_cert_file=/smoke-tls/postgres.crt `
        -c ssl_key_file=/smoke-tls/postgres.key -c ssl_ca_file=/smoke-tls/ca.crt -c hba_file=/smoke-tls/pg_hba.conf | Out-Null
    $createdPg = $true
    $dbReady = $false
    for ($i = 0; $i -lt 30; $i++) {
        docker @dockerArgs exec $pg pg_isready -q -h memora-smoke-pg -U memora_smoke -d memora_smoke
        if ($LASTEXITCODE -eq 0) { $dbReady = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $dbReady) { throw 'Disposable PostgreSQL did not become ready.' }

    if ($StartingRevision) {
        Invoke-SmokeDocker run --rm --pull=never --network $network --mount "$mount,readonly" @environment $Image python -m alembic upgrade $StartingRevision
        $baseline = Invoke-SmokeDocker run --rm --pull=never --network $network --mount "$mount,readonly" @environment $Image python -m alembic current
        Write-Output $baseline
        if ($baseline -notcontains $StartingRevision -and $baseline -notcontains "$StartingRevision (head)") {
            throw "Disposable PostgreSQL did not reach the requested starting revision $StartingRevision."
        }
    }
    # A connection with the temporary client certificate must be encrypted.
    Invoke-SmokeDocker run --rm --pull=never --network $network --mount "$mount,readonly" @environment $image python -m alembic upgrade head
    $revision = Invoke-SmokeDocker run --rm --pull=never --network $network --mount "$mount,readonly" @environment $image python -m alembic current
    Write-Output $revision
    if ($ExpectedRevision -and $revision -notcontains "$ExpectedRevision (head)") {
        throw "Disposable PostgreSQL did not reach $ExpectedRevision using $Image."
    }
    if ($ProjectMemoryRollback) {
        @'
CREATE ROLE memora_rollback_web LOGIN;
GRANT CONNECT ON DATABASE memora_smoke TO memora_rollback_web;
GRANT USAGE ON SCHEMA public TO memora_rollback_web;
GRANT SELECT ON public.alembic_version, public.project_credential, public.project_secret TO memora_rollback_web;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.app_user, public.user_session, public.workspace,
    public.workspace_membership, public.workspace_invitation, public.workspace_project, public.provisioning_job
    TO memora_rollback_web;
DO $$
BEGIN
  IF to_regclass('public.agent_connection') IS NOT NULL THEN
    GRANT SELECT, INSERT ON public.agent_connection TO memora_rollback_web;
    GRANT UPDATE (revoked_at, connected_at, tool_count, last_operation_at) ON public.agent_connection TO memora_rollback_web;
    GRANT SELECT, INSERT, DELETE ON public.agent_project_grant TO memora_rollback_web;
  END IF;
END $$;
GRANT SELECT, INSERT ON public.project_mcp_token TO memora_rollback_web;
GRANT UPDATE (revoked_at, connected_at, tool_count, last_operation_at) ON public.project_mcp_token TO memora_rollback_web;
'@ | docker @dockerArgs exec -i $pg psql -X -q -v ON_ERROR_STOP=1 -U memora_smoke -d memora_smoke
        if ($LASTEXITCODE -ne 0) { throw 'Disposable runtime grants failed.' }
        Invoke-SmokeDocker run -d --pull=never --name $web --network $network --mount "$mount,readonly" `
            @webEnvironment -e 'PORT=10000' -e 'MEMORA_SMOKE_RENDER_PROBE=1' `
            -e 'MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted' $image | Out-Null
    } elseif ($RenderProbe) {
        Invoke-SmokeDocker run -d --pull=never --name $web --network $network --mount "$mount,readonly" `
            @webEnvironment -e 'PORT=10000' -e 'MEMORA_SMOKE_RENDER_PROBE=1' $image | Out-Null
    } else {
        $listen = if ($ServeLocal) { '0.0.0.0' } else { '127.0.0.1' }
        $publish = if ($ServeLocal) { @('-p', '127.0.0.1:8443:8443') } else { @() }
        Invoke-SmokeDocker run -d --pull=never --name $web --network $network --mount "$mount,readonly" @environment `
            @localSettings @publish $Image uvicorn backend.app.main:app --host $listen --port 8443 `
            --ssl-certfile /smoke-tls/web.crt --ssl-keyfile /smoke-tls/web.key --no-access-log | Out-Null
    }
    $createdWeb = $true
    $probe = @'
import json
import os
import re
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

context = ssl.create_default_context(cafile="/smoke-tls/ca.crt")
render_probe = os.environ.get("MEMORA_SMOKE_RENDER_PROBE") == "1"
origin = "http://127.0.0.1:10000" if render_probe else "https://127.0.0.1:8443"

def read(path, host=None):
    headers = {"Accept": "text/html"}
    if render_probe:
        headers["Host"] = host or "memora-smoke.test"
    with urlopen(Request(origin + path, headers=headers), context=context, timeout=4) as response:
        assert response.status == 200
        return response.read().decode()

for attempt in range(20):
    try:
        started = time.monotonic()
        assert json.loads(read("/api/ready")) == {"status": "ready"}
        elapsed_ms = round((time.monotonic() - started) * 1000)
        break
    except URLError:
        if attempt == 19:
            raise
        time.sleep(1)
assert json.loads(read("/api/health")) == {"status": "ok"}
html = read("/app/workspaces/smoke")
asset = re.search(r'src="(/assets/[^"]+\.js)"', html)
assert asset and read(asset.group(1))
if render_probe:
    try:
        read("/api/ready", host="wrong-host.test")
        raise AssertionError("Expected the wrong Host to be rejected.")
    except HTTPError as error:
        assert error.code == 400
    print(f"Render-style internal HTTP probe passed: readiness 200 in {elapsed_ms} ms with matching Host, 400 with wrong Host.")
else:
    print(f"Hosted HTTPS smoke passed: PostgreSQL TLS, readiness 200 in {elapsed_ms} ms, deep link, static asset.")
'@
    $probe | docker @dockerArgs exec -i $web python -B -
    if ($LASTEXITCODE -ne 0) { throw 'Hosted HTTPS smoke probe failed.' }
    if ($ProjectMemoryRollback) {
        Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'verify-project-memory-rollback.py') |
            docker @dockerArgs exec -i -e "MEMORA_ROLLBACK_FIXTURE_OWNER_DSN=$dsn" $web python -B -
        if ($LASTEXITCODE -ne 0) { throw 'Project Memory rollback verification failed.' }
    }
    if ($ServeLocal) {
        $caFile = Join-Path ([IO.Path]::GetTempPath()) "$run-ca.crt"
        Invoke-SmokeDocker cp "${web}:/smoke-tls/ca.crt" $caFile
        Write-Host 'Local MEMORA is running at https://127.0.0.1:8443.'
        Write-Host "Disposable public CA: $caFile"
        Write-Host 'Keep this terminal open. Press Enter to close the local app and discard this session database.'
        $null = Read-Host
    }
} finally {
    if ($createdWeb) { docker @dockerArgs rm -f $web | Out-Null }
    if ($createdPg) { docker @dockerArgs rm -f $pg | Out-Null }
    if ($createdVolume) { docker @dockerArgs volume rm $tls | Out-Null }
    if ($createdNetwork) { docker @dockerArgs network rm $network | Out-Null }
}
