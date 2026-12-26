#Requires -Version 7.4
[CmdletBinding()]
param([string]$DockerImage)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'neon-local-config.ps1')
$settings = Read-MemoraNeonSettings @('NEON_MIGRATOR_DATABASE_URL', 'MEMORA_AUTO_DATABASE_HOST', 'MEMORA_AUTO_DATABASE_NAME')
$database = $settings.MEMORA_AUTO_DATABASE_NAME
$endpoint = $settings.MEMORA_AUTO_DATABASE_HOST
Assert-MemoraNeonUrl $settings.NEON_MIGRATOR_DATABASE_URL $endpoint $database 'neondb_owner'
$python = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv\Scripts\python.exe'
$probe = @'
import json
import sys

import psycopg
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url

try:
    config = json.load(sys.stdin)
    url = make_url(config['NEON_MIGRATOR_DATABASE_URL'])
    if (url.host, url.database, url.username) != (
        config['MEMORA_AUTO_DATABASE_HOST'], config['MEMORA_AUTO_DATABASE_NAME'], 'neondb_owner',
    ) or dict(url.query) != {
        'sslmode': 'verify-full', 'sslrootcert': 'system', 'channel_binding': 'require',
    }:
        sys.exit('The migration URL does not match the approved target or TLS settings.')
    with psycopg.connect(host=url.host, port=url.port or 5432, dbname=url.database,
                         user=url.username, password=url.password, **url.query,
                         connect_timeout=10, row_factory=dict_row) as connection:
        connection.read_only = True
        result = connection.execute('''
            SELECT current_database() AS database, session_user AS session_user, current_user AS current_role,
                   current_setting('server_version') AS postgresql_version,
                   current_setting('transaction_read_only') = 'on' AS read_only,
                   pg_get_userbyid(d.datdba) = current_user AS owns_database,
                   (r.rolcreaterole OR r.rolsuper) AS can_create_roles,
                   has_schema_privilege('public', 'USAGE') AS can_use_public_schema,
                   has_schema_privilege('public', 'CREATE') AS can_create_in_public_schema,
                   has_language_privilege('plpgsql', 'USAGE') AS can_use_plpgsql,
                   to_regclass('public.alembic_version') IS NOT NULL AS has_alembic_history,
                   (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON c.relnamespace = n.oid
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_%'
                      AND c.relkind IN ('r', 'p', 'f', 'S', 'v', 'm')) AS user_relations,
                   (SELECT count(*) FROM pg_roles WHERE rolname IN ('memora_web', 'memora_worker')) AS runtime_roles
            FROM pg_database d JOIN pg_roles r ON r.rolname = current_user
            WHERE d.datname = current_database()
        ''').fetchone()
        if (result['database'], result['session_user'], result['current_role']) != (url.database, url.username, url.username):
            sys.exit('The connected database or role differs from the approved target.')
        if not result['read_only'] or not connection.pgconn.ssl_in_use:
            sys.exit('The inspection requires a read-only transaction and a verified TLS connection.')
        result['verified_tls_hostname'] = url.host
        print(json.dumps(result, indent=2))
except Exception as error:
    code = getattr(error, 'sqlstate', None)
    message = str(error).lower()
    checks = (
        ('password authentication failed', 'password authentication failed'),
        ('certificate verify failed', 'server certificate verification failed'),
        ('root certificate', 'trusted roots unavailable or invalid'),
        ('does not match host name', 'TLS hostname mismatch'),
        ('channel binding', 'TLS channel binding failed'),
        ('could not translate host name', 'DNS resolution failed'),
        ('timeout expired', 'connection timed out'),
        ('connection refused', 'connection refused'),
    )
    reason = next((label for fragment, label in checks if fragment in message), type(error).__name__)
    sys.exit(f'Neon inspection failed ({reason}' + (f', SQLSTATE {code}' if code else '') + ').')
'@
try {
    if ($DockerImage) {
        $settings | ConvertTo-Json -Compress | docker run --rm -i --pull=never `
            -e SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt --entrypoint python $DockerImage `
            -B -c ($probe -replace '\r\n', "`n")
    } else {
        $settings | ConvertTo-Json -Compress | & $python -B -c $probe
    }
    if ($LASTEXITCODE) { throw 'The read-only Neon inspection did not complete.' }
} finally {
    $settings.Clear()
}
