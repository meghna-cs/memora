# Universal Project Memory release checklist

## Build and verify the rollback image

The unmodified `d2d8a9c` image derives its only accepted Alembic head from the migrations it ships. Its head is `0007_revocation_checkpoint`. A database at `0008_project_memory_access` therefore fails the hosted revision check even though its existing tables remain compatible.

From the repository root on Windows, prepare the fallback in a new directory and build it locally.

```powershell
$rollbackContext = Join-Path $env:TEMP ('memora-rollback-' + [guid]::NewGuid().ToString('N'))
.\scripts\prepare-project-memory-rollback.ps1 -OutputDirectory $rollbackContext
docker build -t memora-rollback-0008-local $rollbackContext
.\scripts\smoke-hosted-docker.ps1 -ProjectMemoryRollback
```

The fallback packages the prior React and FastAPI code and the exact `0008` migration. Its hosted startup requires `0008`. The Docker image omits the worker entry point. Use only the fallback's Docker command so its maintenance guard is active. It supports existing accounts, existing workspace and project views, and save, list, and search for manually registered Geniffy keys. It pauses MCP and access-changing writes so the older backend cannot remove and restore access without the new token revocation hooks. Managed project memory is temporarily unavailable. Encrypted credentials, MCP rows and provisioning checkpoints remain in PostgreSQL. Normal session expiration and logout still apply. Resume the current release on the same database with the original encryption and signing keys to restore managed memory and MCP.

The disposable smoke runs the image on an internal Docker network with certificate-verified PostgreSQL, no published ports and no provider access. Its API test substitutes an offline Geniffy transport. The fallback is ready to build locally. Retain the tested image in an approved private release location before migrating production.

## Release sequence

1. **Prepare recovery.** Save the tested fallback image digest and release candidate digest. Confirm a PostgreSQL backup or restore point and rehearse restoration into a separate database. Back up `MEMORA_PROJECT_STORE_KEY` privately and separately from database backups. Record the matching key and backup versions, retain `MEMORA_MCP_SIGNING_KEY` and existing `MEMORA_PROJECT_KEY_*` values, and rehearse the [database restore access reset](#reset-access-after-restoring-a-database). A database restore cannot reverse provider-side issuance or revocation. Reconcile restored job state and credential metadata against the provider before activation.
2. **Verify the database.** In the approved operator environment, set `MEMORA_LOAD_DOTENV=0` and use the direct migration-owner `DATABASE_URL` with `sslmode=verify-full` and a trusted CA. Record `python -m alembic current`, run `python -m alembic upgrade head`, and confirm `0008_project_memory_access (head)`. The existing production chain upgrades from `0007` to `0008`. Schedule the application switch in the same release window because `d2d8a9c` cannot restart on `0008`. The migration adds a job column, the encrypted secret table, and the token table with foreign keys and indexes.
3. **Apply reviewed grants.** Preserve existing workspace and session grants. Give the web login `SELECT` on `project_secret`, `SELECT` and `INSERT` on `project_mcp_token`, and column-level `UPDATE` for `connected_at` and `revoked_at`. Give the separate worker its documented project and job locks, job and credential writes, and `SELECT`, `INSERT`, and `DELETE` on `project_secret`. The worker does not require token access. Keep DDL and schema ownership with the migrator. Apply the database marker `memora:auto:<approved UUID>` only to the approved target. Use the SQL in the [Project Memory operator runbook](project-memory.md#recommended-production-setup).
4. **Configure and deploy the web image.** Set `MEMORA_PROFILE=service`, `MEMORA_LOAD_DOTENV=0`, `MEMORA_WEB_DIST=/app/web`, `FRONTEND_ORIGIN` to the exact HTTPS origin, `DATABASE_URL` to the restricted web login with `sslmode=verify-full`, `PGSSLROOTCERT` to the trusted bundle when needed, `MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted`, `MEMORA_PROJECT_STORE_KEY`, and an independent `MEMORA_MCP_SIGNING_KEY`. Keep existing manual `MEMORA_PROJECT_KEY_*` values. Leave the Geniffy operator key and worker AWS/Vault credentials out of the web environment. Startup validates schema and revision. It does not apply migrations or run provisioning. The legacy demo remains local and hosted startup rejects demo credentials.
5. **Verify the deployment with the worker stopped.** Check `/api/health`, `/api/ready`, sign-in, a project deep link, and save and recall on an approved manually registered project. Confirm a workspace outsider cannot access it. Confirm project and connection status display without exposing provider credentials. Stop if readiness or the manual Project Memory path fails.
6. **Rehearse before activating the worker.** Verify real provisioning, cross-chat recall, isolation across three projects, and token revocation and reconnect in a disposable environment with a separate Geniffy account. For production, run the worker separately with its own TLS-verified `DATABASE_URL`, `MEMORA_PROFILE=service`, `MEMORA_PROVISIONING_ENV=production`, `MEMORA_AUTO_PROVISION=1`, `MEMORA_SECRET_STORE=postgres-encrypted`, `MEMORA_AUTO_DATABASE_ID`, `MEMORA_AUTO_DATABASE_HOST`, `MEMORA_AUTO_DATABASE_NAME`, `MEMORA_AUTO_DATABASE_ROLE`, the shared private `MEMORA_PROJECT_STORE_KEY`, and only there `MEMORA_GENIFFY_OPERATOR_KEY`. Leave `PGSERVICE` and `PGHOSTADDR` unset. Verify the operator account independently before activation. Run `python -m backend.provision_geniffy_worker status` before any activation. After approval, run `python -m backend.provision_geniffy_worker run-queue --activate --once` and inspect the selected step before starting the persistent queue. The automatic command is database-wide. Keep the worker stopped if the disposable rehearsal is incomplete.

If the application must roll back after `0008`, stop the worker and use the tested maintenance image with the same restricted web login. Retain the `0008` schema and all new data. Do not downgrade or stamp the database. For data recovery, restore to a separate target, validate it, then review the cutover and any post-backup changes. [Deployment guide](deployment.md#release-and-verify)

## Reset access after restoring a database

1. Restore into a separate, approved PostgreSQL target. Keep public ingress closed and stop all API instances, workers, and other writers for that target. Confirm the restored database and direct hostname independently. Upgrade the isolated target to the release head with the migration owner if required. Do not use this procedure for an image-only rollback against the existing database.
2. In an operator shell at the release source root, set `MEMORA_LOAD_DOTENV=0`. Supply the restored target's direct, TLS-verified migration-owner `DATABASE_URL` privately in that process. Use `sslmode=verify-full` and a trusted CA. Leave `PGSERVICE`, `PGHOSTADDR`, and `PGOPTIONS` unset. Confirm the command's hostname and database against the recovery record before running it.

   ```powershell
   python -m backend.invalidate_restored_access --expected-host '<direct restored host>' `
     --expected-database '<restored database name>' --confirm-offline-restore
   ```

3. Require exit code zero and the message confirming both tables are empty. The command removes all browser sessions and MCP tokens in one transaction and leaves project credentials, users, memberships, and memory records in place. It is safe to rerun before reopening ingress. If the command fails, keep ingress closed. Changing `MEMORA_MCP_SIGNING_KEY` alone only invalidates upstream session wrappers and does not invalidate the restored bearer tokens.
4. Reconcile provider credentials and provisioning jobs before enabling the worker. With public ingress still closed, start the web service for an operator-only check. Verify that an old browser cookie and MCP token receive `401`; sign in again and confirm a new connection token works for an approved project. Open ingress only after those checks pass. Users must sign in and reconnect their agents after a database restore.
