# Run from a Windows Docker Desktop workstation with both images cached locally.
$ErrorActionPreference = 'Stop'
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

function Invoke-SmokeDocker {
    docker @dockerArgs @args
    if ($LASTEXITCODE -ne 0) { throw "Local Docker smoke command failed (exit $LASTEXITCODE)." }
}

$createdNetwork = $createdVolume = $createdPg = $createdWeb = $false
try {
    Invoke-SmokeDocker image inspect --format '{{.Id}}' postgres:16 memora-pilot
    Invoke-SmokeDocker network create --internal $network | Out-Null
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
printf '%s\n' 'local all all trust' 'hostssl memora_smoke memora_smoke all cert' > "$t/pg_hba.conf"
chmod 644 "$t"/*.crt "$t/pg_hba.conf"
chown postgres "$t/postgres.key"
chown 10001 "$t/web.key" "$t/client.key"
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

    # A connection with the temporary client certificate must be encrypted.
    Invoke-SmokeDocker run --rm --pull=never --network $network --mount "$mount,readonly" @environment memora-pilot python -m alembic upgrade head
    Invoke-SmokeDocker run --rm --pull=never --network $network --mount "$mount,readonly" @environment memora-pilot python -m alembic current
    Invoke-SmokeDocker run -d --pull=never --name $web --network $network --mount "$mount,readonly" @environment `
        memora-pilot uvicorn backend.app.main:app --host 127.0.0.1 --port 8443 `
        --ssl-certfile /smoke-tls/web.crt --ssl-keyfile /smoke-tls/web.key --no-access-log | Out-Null
    $createdWeb = $true
    $probe = @'
import json
import re
import ssl
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

context = ssl.create_default_context(cafile="/smoke-tls/ca.crt")
origin = "https://127.0.0.1:8443"

def read(path):
    with urlopen(Request(origin + path, headers={"Accept": "text/html"}), context=context, timeout=3) as response:
        assert response.status == 200
        return response.read().decode()

for attempt in range(20):
    try:
        assert json.loads(read("/api/ready")) == {"status": "ready"}
        break
    except URLError:
        if attempt == 19:
            raise
        time.sleep(1)
assert json.loads(read("/api/health")) == {"status": "ok"}
html = read("/app/workspaces/smoke")
asset = re.search(r'src="(/assets/[^"]+\.js)"', html)
assert asset and read(asset.group(1))
print("Hosted smoke passed: PostgreSQL TLS, HTTPS, readiness, deep link, static asset.")
'@
    $probe | docker @dockerArgs exec -i $web python -B -
    if ($LASTEXITCODE -ne 0) { throw 'Hosted HTTPS smoke probe failed.' }
} finally {
    if ($createdWeb) { docker @dockerArgs rm -f $web | Out-Null }
    if ($createdPg) { docker @dockerArgs rm -f $pg | Out-Null }
    if ($createdVolume) { docker @dockerArgs volume rm $tls | Out-Null }
    if ($createdNetwork) { docker @dockerArgs network rm $network | Out-Null }
}
