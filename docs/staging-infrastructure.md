# Phase 4B Step 3 — Isolated staging infrastructure

Use this checklist only after infrastructure setup is separately approved. It ends with database-only status and a synthetic AWS test. Keep the local worker stopped and `MEMORA_GENIFFY_OPERATOR_KEY` unset throughout. Record the staging AWS account, key ARN, Neon project and direct endpoint, database marker UUID, migration revision, and check results in the restricted operator record. Exclude passwords and secret values.

## 1. Establish the staging boundary

- Use a dedicated staging AWS account and a fresh Neon project in AWS Singapore. Create the database `memora_staging` under the staging Neon migration owner. Do not branch or restore from production. Copy no production users, settings, projects, or provider state. Use Neon's **Connect → Direct connection** hostname, without `-pooler`.
- Use separate administrative and worker AWS sessions. The database migrator owns the database and schema. The local worker logs in as `memora_staging_worker`. If a staging API is added, give it its own database login and leave AWS and Geniffy operator credentials out of its environment. Production remains independent.
- Use a trusted operator workstation with PowerShell 7, current `psql`/libpq, and Python. AWS CLI commands run in CloudShell. In a local worker environment, install `python -m pip install -r backend/requirements-worker.txt` from the repository root. Use an approved CA trust store. [Neon connection configuration](https://neon.com/docs/connect/connect-from-any-app) · [PostgreSQL TLS verification](https://www.postgresql.org/docs/current/libpq-ssl.html)

## 2. Configure the staging AWS identities and KMS key

Follow the [IAM and CloudShell runbook](staging-cloudshell.md) to bootstrap the staging KMS key, the console-only IAM user with MFA, and the synthetic-only canary role. The [provisioning worker permissions](staging-worker-iam.json) and [worker trust](staging-worker-trust.json) are reserved for a separate workload identity. The AWS setup does not depend on IAM Identity Center.

## 3. Verify AWS with the synthetic canary

Use Singapore CloudShell to verify the authenticated console user and assume the synthetic-only canary role from the [IAM and CloudShell runbook](staging-cloudshell.md). Record the key ARN, canary name, exact version, and scheduled deletion date. Keep temporary AWS credentials inside CloudShell. Continue with PostgreSQL setup and database-only worker status from the local workstation.

## 4. Mark and migrate the fresh staging PostgreSQL database

In a separate administrator shell, set `$dbHost` to the exact direct hostname from the approved staging project, `$dbOwner` to the staging database owner and `$rootCert` to `system` if supported by libpq or an absolute trusted CA bundle path. Generate and record one UUID for this database with `[guid]::NewGuid().ToString()`. Connect as the owner and enter its password at the prompt.

```powershell
$dbHost = '<approved direct staging Neon hostname>'
$dbOwner = '<staging migration owner role>'
$rootCert = 'system'
$dbMarker = [guid]::NewGuid().ToString()
psql -X -W -v ON_ERROR_STOP=1 -v staging_marker="memora:staging:$dbMarker" "host=$dbHost port=5432 dbname=memora_staging user=$dbOwner sslmode=verify-full sslrootcert='$rootCert'"
```

In that **staging owner psql session**, check the target before writing the comment. Expect database `memora_staging`, the owner login for both user columns, `ssl = t`, and `fresh = t`. If the database already holds staging data or a marker, stop and verify the recorded provisioning state before proceeding. Never reuse a marker from another database or overwrite one on a retry.

```sql
SELECT current_database(), session_user, current_user,
       (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl,
       NOT EXISTS (SELECT 1 FROM pg_catalog.pg_tables WHERE schemaname = 'public') AS fresh,
       pg_catalog.shobj_description(oid, 'pg_database') AS marker
FROM pg_catalog.pg_database WHERE datname = current_database();
COMMENT ON DATABASE memora_staging IS :'staging_marker';
SELECT pg_catalog.shobj_description(oid, 'pg_database')
FROM pg_catalog.pg_database WHERE datname = 'memora_staging';
```

Expect `memora:staging:<recorded UUID>`. Exit `psql`. Set the owner connection URL in the admin shell for the migration only. The helper below prompts for the password, percent-encodes it, and passes it to the child process via `DATABASE_URL`. Use a bare role name and the exact verified host. Keep this shell off shared terminals and out of transcripts. `MEMORA_LOAD_DOTENV=0` prevents Alembic settings from loading a local `.env`.

```powershell
function Set-MemoraStagingDatabaseUrl([string]$Role) {
    $dbPassword = Read-Host 'Staging PostgreSQL password' -AsSecureString
    try {
        $encodedPassword = [Uri]::EscapeDataString((ConvertFrom-SecureString $dbPassword -AsPlainText))
        $encodedRoot = [Uri]::EscapeDataString($rootCert)
        $env:DATABASE_URL = "postgresql+psycopg://${Role}:${encodedPassword}@${dbHost}:5432/memora_staging?sslmode=verify-full&sslrootcert=$encodedRoot"
    } finally {
        $dbPassword.Dispose()
    }
}
$env:MEMORA_LOAD_DOTENV = '0'
$env:MEMORA_PROFILE = 'service'
try {
    Set-MemoraStagingDatabaseUrl $dbOwner
    python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Staging migration failed.' }
    python -m alembic current
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify the staging migration revision.' }
} finally {
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
}
```

Expect `0008_project_memory_access (head)`. Use the owner for later migrations. The worker requires this schema and cannot apply migrations.

## 5. Create the restricted PostgreSQL worker login

Reconnect to the **staging database as owner** with the same `psql` command. Use a unique disposable password in the `NOLOGIN` statement below. A literal in SQL can be retained in logs. Reset it to a Neon-generated worker password in the **staging** console while the role is still `NOLOGIN`, then enable login from `psql`. SQL-created roles avoid the `neon_superuser` membership granted to Neon Console-created roles. Keep the generated password in the operator password manager. [Neon restricted-role procedure](https://neon.com/docs/manage/roles#create-a-restricted-role-without-exposing-its-password)

```sql
BEGIN;
CREATE ROLE memora_staging_worker NOLOGIN NOINHERIT NOCREATEDB NOCREATEROLE
  PASSWORD '<disposable strong password, never the final worker password>';
REVOKE CONNECT, TEMPORARY ON DATABASE memora_staging FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE memora_staging TO memora_staging_worker;
GRANT USAGE ON SCHEMA public TO memora_staging_worker;
GRANT SELECT ON public.alembic_version, public.workspace, public.workspace_project,
  public.provisioning_job, public.project_credential TO memora_staging_worker;
GRANT UPDATE (updated_at) ON public.workspace_project TO memora_staging_worker;
GRANT UPDATE (status, phase, attempt_number, attempt_id, provider_key_name, secret_backend,
  last_error_code, last_error_message, provider_request_id, revoked_key_id,
  requested_expiry, started_at, updated_at, completed_at, available_at,
  lease_token, lease_until, failure_count)
  ON public.provisioning_job TO memora_staging_worker;
GRANT INSERT ON public.project_credential TO memora_staging_worker;
GRANT UPDATE (status, revoked_at) ON public.project_credential TO memora_staging_worker;
COMMIT;
```

After rotating the throwaway password through the Neon Console, run `ALTER ROLE memora_staging_worker LOGIN;` in the owner session. The worker needs `UPDATE` on one project column for `FOR NO KEY UPDATE OF workspace_project`. It reads `workspace` for the relationship check, locks and updates existing jobs, and inserts/updates credential metadata. It gets no project archive writes, job enqueue permission, auth-table access, sequence grants, DDL, ownership, or inherited/default table grants. The dedicated login can read these granted tables throughout staging. Approved-job selection is enforced by the worker. [PostgreSQL row locking privileges](https://www.postgresql.org/docs/current/sql-select.html)

## 6. Verify TLS, database privileges and worker status

Run this from the worker shell with `$dbHost` and `$rootCert` set to the independently recorded staging values. Enter the worker password at the prompt. Expect `memora_staging`, both role columns `memora_staging_worker`, the exact UUID marker, `owns_database = f`, `tls = t`, and `0008_project_memory_access`.

```powershell
psql -X -W -v ON_ERROR_STOP=1 "host=$dbHost port=5432 dbname=memora_staging user=memora_staging_worker sslmode=verify-full sslrootcert='$rootCert'"
```

```sql
SELECT current_database(), session_user, current_user,
       pg_catalog.shobj_description(d.oid, 'pg_database') AS marker,
       pg_catalog.pg_has_role(d.datdba, 'MEMBER') AS owns_database,
       (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid = pg_backend_pid()) AS tls
FROM pg_catalog.pg_database AS d WHERE d.datname = current_database();
SELECT version_num FROM public.alembic_version;
SELECT pg_has_role(current_user, 'neon_superuser', 'MEMBER') AS neon_admin,
       has_schema_privilege(current_user, 'public', 'CREATE') AS schema_create,
       has_database_privilege(current_user, current_database(), 'TEMP') AS db_temp,
       has_database_privilege(current_user, current_database(), 'CREATE') AS db_create,
       has_table_privilege(current_user, 'public.app_user', 'SELECT') AS user_read,
       has_table_privilege(current_user, 'public.provisioning_job', 'INSERT') AS enqueue,
       has_column_privilege(current_user, 'public.workspace_project', 'archived_at', 'UPDATE') AS archive_write,
       has_table_privilege(current_user, 'public.alembic_version', 'UPDATE') AS migrate;
BEGIN;
SELECT id FROM public.workspace_project WHERE false FOR NO KEY UPDATE;
SELECT id FROM public.provisioning_job WHERE false FOR UPDATE SKIP LOCKED;
UPDATE public.provisioning_job SET status = status WHERE false;
INSERT INTO public.project_credential (id) SELECT id FROM public.project_credential WHERE false;
UPDATE public.project_credential SET revoked_at = revoked_at WHERE false;
ROLLBACK;
```

Every privilege probe should return `f`. The lock and write probes should succeed with zero rows. Review `\du memora_staging_worker` for unexpected memberships. `ssl = t` proves TLS on the connection. The client-side `sslmode=verify-full` and trusted roots enforce certificate and hostname verification. The worker activation gate independently verifies the live login, database, ownership, TLS status and marker, then checks the current Alembic head and the selected job's workspace, project and reserved space. The `status` subcommand only checks schema presence and reads queue metadata. It does not evaluate the activation gate. [libpq connection parameters](https://www.postgresql.org/docs/current/libpq-connect.html)

In the worker shell define `Set-MemoraStagingDatabaseUrl` from section 4, then set the following process-only configuration. Keep all `MEMORA_STAGING_*` approval fields blank until recording a separately approved job. Nothing in this checklist creates a job. The current CLI requires the matching job UUID both in configuration and as an explicit argument for future activation.

```powershell
$env:MEMORA_LOAD_DOTENV = '0'
$env:MEMORA_PROFILE = 'service'
$env:MEMORA_PROVISIONING_ENV = 'staging'
$env:MEMORA_SECRET_STORE = 'aws'
$env:MEMORA_AWS_SECRET_PREFIX = 'memora/staging/project-key'
$env:MEMORA_AWS_KMS_KEY_ARN = '<full verified staging KMS key ARN>'
try {
    Set-MemoraStagingDatabaseUrl 'memora_staging_worker'
    python -m backend.provision_geniffy_worker status
    if ($LASTEXITCODE -ne 0) { throw 'Staging worker database-only status failed.' }
} finally {
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
}
```

Expect `{"queue": {}, "expired_leases": 0}` on a fresh staging database. Future activation variables, to record only after approval:

| Variable | Verified staging value |
|---|---|
| `MEMORA_STAGING_DATABASE_ID` | UUID in the database comment |
| `MEMORA_STAGING_DATABASE_HOST` | Exact independently verified direct hostname |
| `MEMORA_STAGING_DATABASE_NAME` | `memora_staging` |
| `MEMORA_STAGING_DATABASE_ROLE` | `memora_staging_worker` |
| `MEMORA_STAGING_JOB_ID` | Exact approved job UUID |
| `MEMORA_STAGING_WORKSPACE_ID` | Workspace UUID for that job |
| `MEMORA_STAGING_PROJECT_ID` | Project UUID for that job |
| `MEMORA_GENIFFY_OPERATOR_KEY` | Separate staging account credential, supplied only to the local worker during a future approved activation |

The worker accepts `sslmode`, `sslrootcert`, `channel_binding`, `sslcert` and `sslkey` query options. Use only needed options from that set in the worker URL. Database-only status needs no AWS session. Before any separately approved live local activation, verify the worker's own workload identity can assume its role and set `AWS_REGION=ap-southeast-1`. Keep session credentials out of the repository and environment files.

## 7. Stop, roll back and control cost

- **Close operator sessions.** Clear `DATABASE_URL` and close the local PowerShell session. Follow the [CloudShell cleanup and IAM revocation procedure](staging-cloudshell.md#4-rollback-and-cleanup) in AWS.
- **Pause staging at the database boundary.** With the worker stopped, connect directly as the staging owner and run `ALTER ROLE memora_staging_worker NOLOGIN;` and `COMMENT ON DATABASE memora_staging IS NULL;` after confirming the database identifier. This blocks fresh worker logins and removes the activation marker. Existing connections must close. A new approved staging setup must use a freshly recorded marker. Keep the database and its audit evidence if an issued credential or incomplete job must be reconciled. Tear down a truly unused staging project only after a separate data-retention decision.
- **Clean up AWS in order.** Reconcile the synthetic canary by its exact name and inspect `DeletedDate`. After any future live run, resolve outstanding attempts and confirm and checkpoint Geniffy revocation before scheduling associated secrets for deletion. Keep the staging KMS key available through all required secret recovery and data retention windows. Once the bootstrap key administrator confirms there are no dependent secrets, backups, or pending reconciliations, use KMS **Key actions → Schedule key deletion**, with a 30-day review window. A key pending deletion cannot perform cryptographic operations. Use **Cancel key deletion** followed by **Enable** if recovery is necessary. Remove dedicated IAM assignments/policies after cleanup, and keep the audit record. [KMS deletion and recovery](https://docs.aws.amazon.com/kms/latest/developerguide/deleting-keys.html)
- **Estimate before creating resources.** The published examples are USD 1 per customer-managed KMS key per month and USD 0.40 per secret-month plus USD 0.05 per 10,000 Secrets Manager API calls. At those example rates, one key and two full-month secrets are about USD 1.80 before API calls, KMS requests, key rotations, tax, or database charges. Budget for overlapping secrets during rotation because each issuance attempt creates a separate secret. Verify Singapore prices and current account credits, check the Neon staging plan's project and compute limits, and create a small budget alert. The local worker avoids a separate hosting bill. [AWS KMS pricing](https://aws.amazon.com/kms/pricing/) · [AWS Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/) · [Neon pricing](https://neon.com/pricing)
