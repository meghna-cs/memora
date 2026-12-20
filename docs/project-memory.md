# Project Memory in Codex

Each workspace project reserves its own Geniffy space. MEMORA authorizes access using workspace membership and forwards MCP calls with the project's restricted credential. Codex receives a MEMORA connection token valid for up to eight hours. You can revoke it in the project panel. Signing out, loss of membership, or archival also invalidates affected tokens. Restoring the project or rejoining the workspace requires a new token. The panel shows the last successful MCP handshake for each connection.

## Connect in VS Code

1. Sign in to MEMORA and open an active workspace project. Wait for **Project memory ready**. Use **Check memory status** to refresh a pending project.
2. Open **Connect Codex in VS Code** and copy the TOML entry into the Codex user configuration (`~/.codex/config.toml`, accessible through the Codex extension settings). This contains a URL and an environment variable name.
3. Create and copy the connection token. In a dedicated terminal, set the variable named in the configuration, then start VS Code from that terminal. Fully exit existing VS Code processes first so the extension inherits the new environment. In PowerShell, substitute the variable name shown for your project and enter the token only at the masked prompt.

   ```powershell
   $variable = '<environment variable shown in the project panel>'
   $token = Read-Host 'MEMORA connection token' -AsSecureString
   try {
       [Environment]::SetEnvironmentVariable(
           $variable, [pscredential]::new('memora', $token).GetNetworkCredential().Password, 'Process'
       )
       code .
   } finally {
       [Environment]::SetEnvironmentVariable($variable, $null, 'Process')
       $token.Dispose()
   }
   ```

   The token is available to VS Code while it runs. Keep it out of shell commands, TOML, source control, screenshots, and logs. Clear the clipboard after pasting into the prompt.

4. In Codex, use `/mcp` and select the server shown in the project panel. Use `search` and `fetch` to read the original source. When saving a decision, failed approach, or verified fix with `remember`, label it accordingly and include file references, evidence, and the verification command or the reason verification is pending. Save a handoff with a stable `key`, such as `handoff-market-sync`, then use the same key to update it. Use `correct` for superseded knowledge and `forget` only after explicit approval. The connection selects the project space automatically. [Codex MCP configuration](https://developers.openai.com/codex/mcp/) · [Geniffy tools](https://docs.geniffy.com/mcp/tools)

For a demonstration, save a unique synthetic engineering decision in Project A. Open a new Codex chat and search the same server for it. Connect Project B using its own config and token, and search for the same decision there. For an expired token, create a fresh one, replace the process environment value, and restart the extension. For a permission error, check membership, project archival state, and the server URL for the selected project. Starting a new chat does not create a new memory space.

## Hosted operator configuration

### Recommended production setup

Use the existing Render web service and Neon database with `postgres-encrypted`. The Render environment store serves manual keys but cannot persist keys issued by a worker. The encrypted store writes AES-256-GCM ciphertext to PostgreSQL, binds it to its immutable reference, and holds the encryption key outside the database in private process settings. Vault remains optional. The worker can run on a trusted operator-managed host and must stay running for automatic dispatch. It is the only process that receives the Geniffy operator key.

1. In an approved release window, use the database owner and the [TLS-verified migration procedure](deployment.md#release-and-verify). Run `python -m alembic upgrade head` and `python -m alembic current`. Expect `0008_project_memory_access`. It adds two tables and a nullable job field without changing existing rows. Coordinate migration and deployment because the previous image checks for its own exact schema revision at startup. Build and retain the [rollback maintenance image](project-memory-release.md#build-and-verify-the-rollback-image) before applying the revision. Preserve the new tables and their records during rollback.
2. Using the database owner, apply the reviewed privileges below after confirming `memora_app` is the runtime login and `memora_project_worker` is the separate, precreated login. Keep the runtime's existing grants on its workspace and project tables. Confirm the database and its current comment before setting the marker. Replace `<database-name>` and `<approved UUID>` with the approved database name and a new UUID shared only as a configuration identifier.

   ```sql
   GRANT SELECT ON public.project_secret TO memora_app;
   GRANT SELECT, INSERT ON public.project_mcp_token TO memora_app;
   GRANT UPDATE (revoked_at, connected_at) ON public.project_mcp_token TO memora_app;

   GRANT CONNECT ON DATABASE "<database-name>" TO memora_project_worker;
   GRANT USAGE ON SCHEMA public TO memora_project_worker;
   GRANT SELECT ON public.alembic_version, public.workspace, public.workspace_project,
     public.provisioning_job, public.project_credential TO memora_project_worker;
   GRANT UPDATE (updated_at) ON public.workspace_project TO memora_project_worker;
   GRANT INSERT ON public.provisioning_job TO memora_project_worker;
   GRANT UPDATE (status, phase, attempt_number, attempt_id, provider_key_name, secret_backend,
     last_error_code, last_error_message, provider_request_id, revoked_key_id, requested_expiry,
     started_at, updated_at, completed_at, available_at, lease_token, lease_until, failure_count)
     ON public.provisioning_job TO memora_project_worker;
   GRANT INSERT ON public.project_credential TO memora_project_worker;
   GRANT UPDATE (status, revoked_at) ON public.project_credential TO memora_project_worker;
   GRANT SELECT, INSERT, DELETE ON public.project_secret TO memora_project_worker;
   COMMENT ON DATABASE "<database-name>" IS 'memora:auto:<approved UUID>';
   ```

3. In the Render web service add `MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted`, `MEMORA_PROJECT_STORE_KEY` and `MEMORA_MCP_SIGNING_KEY`. Use distinct independently generated base64url values with 32 random bytes each. Keep the existing `MEMORA_PROJECT_KEY_*` values, restricted runtime `DATABASE_URL` with `sslmode=verify-full`, trusted CA, `FRONTEND_ORIGIN`, `MEMORA_PROFILE=service`, and `MEMORA_LOAD_DOTENV=0`. Back up the wrapping key privately so restored database backups can be decrypted. Replacing it without migrating the ciphertext makes existing keys unreadable. Replacing the MCP signing key resets upstream MCP sessions, while the separately stored connection tokens retain their original expiry and revocation state.
4. In the separate worker process set `MEMORA_PROFILE=service`, `MEMORA_PROVISIONING_ENV=production`, `MEMORA_AUTO_PROVISION=1`, `MEMORA_SECRET_STORE=postgres-encrypted`, `MEMORA_AUTO_DATABASE_ID`, `MEMORA_AUTO_DATABASE_HOST`, `MEMORA_AUTO_DATABASE_NAME`, `MEMORA_AUTO_DATABASE_ROLE`, `DATABASE_URL`, `MEMORA_PROJECT_STORE_KEY`, and `MEMORA_GENIFFY_OPERATOR_KEY`. The store key must be identical to the web setting. Use the worker login on the approved direct PostgreSQL host, `sslmode=verify-full`, and a trusted `PGSSLROOTCERT` file or URL-level `sslrootcert`. Leave `PGSERVICE` and `PGHOSTADDR` unset. Use the approved account-level Geniffy credential in the worker environment only.
5. After deploying the reviewed image, check `/api/ready` and a manually registered project. Use `python -m backend.provision_geniffy_worker status` to inspect the queue without provider requests. After explicit activation approval, run `python -m backend.provision_geniffy_worker run-queue --activate`. `--once` processes at most one job step in the approved database. The queue is database-wide, so exercise it against a separate approved test database before enabling production. Stop the worker to pause provisioning while existing projects continue on valid keys.

For manual-only mode, keep `MEMORA_WORKSPACE_MEMORY_STORE=render-env` with the MCP signing key and appropriate runtime token grants. For already issued Vault-managed keys, configure `MEMORA_VAULT_ADDR`, `MEMORA_VAULT_MOUNT`, and `MEMORA_VAULT_RUNTIME_TOKEN` alongside the encrypted store to keep those keys readable. Vault mode itself remains supported for worker-managed keys. Finish pending attempts in their original storage backend before switching. The encrypted worker processes its own references and never takes over active manual or Vault credentials. The manual `run --job` command remains staging-only.

New projects enqueue durable jobs. Automatic dispatch also queues unarchived projects with no prior jobs or credentials and rotates its managed credentials nearing expiry. Review jobs that enter `operator_review` using the existing [reconciliation procedure](provider-provisioning.md). Archive blocks new issuance. The project panel refreshes membership and status through MEMORA, while the backend coalesces fresh Geniffy reads within each approved project and credential context.
