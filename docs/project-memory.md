# Connect agents to project memory

Each workspace project reserves its own Geniffy space. MEMORA authorizes access using workspace membership and forwards MCP calls with the project's restricted credential. Codex receives a MEMORA connection token valid for up to eight hours. You can revoke it in the project panel. Signing out, loss of membership, or archival also invalidates affected tokens. Restoring the project or rejoining the workspace requires a new token. The panel shows the last successful MCP handshake for each connection.

Open **Agent Connections** in a ready project. The connection guide includes a secret-free install command or configuration, a masked PowerShell prompt, and the project-specific URL. Codex was verified against live project memory. The Claude Code and Gemini CLI paths use documented HTTP configuration and require client testing. ChatGPT’s private connector requires an OAuth integration and a reachable endpoint. The tool catalog comes from Geniffy MCP. Review and analytics controls in the dashboard can differ from tools offered to agents. [Codex CLI](https://learn.chatgpt.com/docs/cli/reference) · [Claude Code](https://code.claude.com/docs/en/mcp) · [Gemini CLI](https://geminicli.com/docs/tools/mcp-server/) · [ChatGPT authentication](https://developers.openai.com/plugins/build/auth)

The agent label records the selected setup guide. Connected indicates a successful authenticated handshake. A tool count is shown only after a complete single-page discovery response. Activity shows the last successful tool call. MEMORA stores timestamps and counts without recording tool arguments or responses. Existing tokens remain valid and appear under Existing connection.

## Connect in VS Code

1. Sign in to MEMORA and open an active workspace project. Wait for **Project memory ready**. Use **Check memory status** to refresh a pending project.
2. Choose **Connect OpenAI Codex** and run the provided `codex mcp add` command. You can also copy the TOML entry into the Codex user configuration (`~/.codex/config.toml`, accessible through the Codex extension settings). Both methods reference the token variable by name.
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

   For the disposable Docker app at `https://127.0.0.1:8443`, use the CA certificate printed by the local launcher. Set `$env:CODEX_CA_CERTIFICATE = (Resolve-Path -LiteralPath '<local CA certificate path>').Path` in that same PowerShell terminal before running `code .`. The Codex process uses this PEM to verify the local HTTPS endpoint. If you already rely on a custom CA bundle, use a PEM containing both the required existing CA certificates and the verified local CA. Refresh the path when recreating the disposable stack. Keep the TOML URL as a plain URL.

4. In Codex, use `/mcp` and select the server shown in the project panel. Use `search` and `fetch` to read the original source. When saving a decision, failed approach, or verified fix with `remember`, label it accordingly and include file references, evidence, and the verification command or the reason verification is pending. Save a handoff with a stable `key`, such as `handoff-market-sync`, then use the same key to update it. Use `correct` for superseded knowledge and `forget` only after explicit approval. The connection selects the project space automatically. [Codex MCP configuration](https://developers.openai.com/codex/mcp/) · [Geniffy tools](https://docs.geniffy.com/mcp/tools)

For a demonstration, save a unique synthetic engineering decision in Project A. Open a new Codex chat and search the same server for it. Connect Project B using its own config and token, and search for the same decision there. For an expired token, create a fresh one, replace the process environment value, and restart the extension. For a permission error, check membership, project archival state, and the server URL for the selected project. Starting a new chat does not create a new memory space.

Other clients can use the same project endpoint when they support Streamable HTTP MCP and a custom bearer token. Use the URL from the project panel and pass the MEMORA connection token in the Authorization header through the client's credential mechanism. A cloud-hosted client cannot reach your machine's loopback address. A local client must trust the local HTTPS certificate. Client-specific connection flows still need testing before advertising them as supported.

## Hosted operator configuration

### Recommended production setup

Use the existing Render web service and Neon database with `postgres-encrypted`. The Render environment store serves manual keys but cannot persist keys issued by a worker. The encrypted store writes AES-256-GCM ciphertext to PostgreSQL, binds it to its immutable reference, and holds the encryption key outside the database in private process settings. Vault remains optional. The worker can run on a trusted operator-managed host and must stay running for automatic dispatch. It is the only process that receives the Geniffy operator key.

1. Before a hosted migration, rehearse the [TLS-verified migration procedure](deployment.md#release-and-verify) on a disposable target. The current head is `0011_agent_connections`. It adds nullable connection metadata and preserves existing token records. The preceding `0010_managed_geniffy_binding` revision leaves legacy projects unbound. Coordinate migration and deployment because each image checks its exact schema revision at startup. Retain a tested schema-compatible rollback image.
2. Using the database owner, apply the reviewed privileges below after confirming `memora_app` is the runtime login and `memora_project_worker` is the separate, precreated login. Keep the runtime's existing grants on its workspace and project tables. Confirm the database and its current comment before setting the marker. Replace `<database-name>` and `<approved UUID>` with the approved database name and a new UUID shared only as a configuration identifier.

   ```sql
   GRANT SELECT ON public.project_secret TO memora_app;
   GRANT SELECT, INSERT ON public.project_mcp_token TO memora_app;
   GRANT UPDATE (revoked_at, connected_at, tool_count, last_operation_at) ON public.project_mcp_token TO memora_app;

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
4. Configure the approved database identity and the new worker-only master, fingerprint and probe settings described in the [provider runbook](provider-provisioning.md#deployment-preparation). Set the same approved `MEMORA_MANAGED_GENIFFY_BINDING` UUID in the worker and in the web process when new project enrollment is approved. Use the current migration head and keep `MEMORA_PROJECT_STORE_KEY` identical across the two processes.
5. After deploying the reviewed image, check `/api/ready` and a manually registered project. Use `python -m backend.provision_geniffy_worker status` to inspect the queue without provider requests. Keep activation disabled until the isolated rehearsal and release are approved. Automatic dispatch processes only projects created with the matching binding. Stop the worker to pause provisioning while existing projects continue on valid keys.

For manual-only mode, keep `MEMORA_WORKSPACE_MEMORY_STORE=render-env` with the MCP signing key and appropriate runtime token grants. For already issued Vault-managed keys, configure `MEMORA_VAULT_ADDR`, `MEMORA_VAULT_MOUNT`, and `MEMORA_VAULT_RUNTIME_TOKEN` alongside the encrypted store to keep those keys readable. Vault mode itself remains supported for worker-managed keys. Finish pending attempts in their original storage backend before switching. The encrypted worker processes its own references and never takes over active manual or Vault credentials. The manual `run --job` command remains staging-only.

New projects enqueue durable jobs. Automatic dispatch also queues unarchived projects with no prior jobs or credentials and rotates its managed credentials nearing expiry. Review jobs that enter `operator_review` using the existing [reconciliation procedure](provider-provisioning.md). Archive blocks new issuance. The project panel refreshes membership and status through MEMORA, while the backend coalesces fresh Geniffy reads within each approved project and credential context.
