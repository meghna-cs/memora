# Account Agent Connections

## Connect a client

Open **Workspaces → Agent Connections**. Choose Codex, Claude Code, Gemini CLI, Cursor, Windsurf Cascade or VS Code Copilot under **Connect an agent**. Copy the credential once and store it in a secret manager before closing the dialog. The browser generates 32 random bytes using Web Crypto and registers a SHA-256 digest. MEMORA combines the returned public connection ID and the original random value locally for the clipboard. The account API never returns the bearer. Use a secure browser origin with clipboard access.

The account initially grants zero projects. Select a workspace and grant each desired project explicitly. Repeat for other workspaces. A project may be selected before its provider is ready. Memory calls require a verified, active project credential. **Manage access** can add or remove individual grants later. **Revoke agent** blocks all projects and sessions for that credential. Browser logout leaves the independent agent connected. Connections expire after 30 days. To replace a lost or expired credential, create a new connection and select grants again. Revoke the obsolete connection.

Register the single Streamable HTTP endpoint `/api/mcp/account` using the generated client command or JSON configuration. Launch the client with the generated environment variable from a masked prompt. Keep the bearer out of command arguments and config files. For local HTTPS use the launcher CA bundle with CODEX_CA_CERTIFICATE or NODE_EXTRA_CA_CERTS as appropriate. A 401 indicates a credential or session problem. Reinitialize with the correct environment variable. A 403 requires checking grants and current user permissions. A 409 can indicate a missing, expired or changed project credential. Rediscover the project and verify provider readiness before retrying. Check the outcome of a write before retrying it.

## MCP contract

The gateway handles initialize, notifications/initialized, ping, tools/list and tools/call. Send the bearer on each POST. Return the signed Mcp-Session-Id from initialization and the negotiated MCP-Protocol-Version. Supported protocol versions are 2025-03-26, 2025-06-18 and 2025-11-25. GET returns 405. A successful handshake records connected_at. Discovery records three gateway tools. The project-specific catalog is separate.

1. Call `list_projects` with an empty object. The result includes authorized project IDs, project names, workspace IDs and workspace names. Resolve ambiguous names before acting.
2. Call `list_memory_tools` with the chosen `project_id`. The gateway loads the authorized project's native catalog, consumes up to 16 pages in the same downstream session and returns supported schemas. Available operations are drawn from ask, briefing, correct, fetch, forget, remember, search, sessions and skills.
3. Call `call_memory_tool` with the same explicit ID, the native tool name and its arguments. For example, the following is the arguments object of a search. Replace the ID with one returned by discovery.

```json
{
  "project_id": "00000000-0000-0000-0000-000000000000",
  "tool": "search",
  "arguments": {"query": "deployment decision"}
}
```

For a write use `remember` with text. Pass the resulting source ID to `fetch` using the same project ID. Each operation resolves its context independently. Never pass a Geniffy space or use native project metadata to select a MEMORA project.

## Authorization and lifecycle

Every request verifies the account bearer, expiry, revocation and active owner. Discovery and memory operations also require a live grant for the owner's current membership, an unarchived project and current role or explicit project access. Revoking user access or archiving a project removes affected agent grants. Membership deletion cascades. Demotion to member clears that membership's agent grants. Rejoining, restoring and creating projects require fresh selection.

Each invocation initializes a private downstream session using the existing restricted provider binding. The client rechecks authorization and credential identity around provider requests. No downstream session, mutable selected project or provider cursor is shared across calls. In-flight writes that have already reached Geniffy may complete during revocation. The gateway never automatically replays writes. Tool metadata and cached reads remain project-specific. The provisioning worker retains exclusive use of the central Geniffy master key.

## Local upgrade and compatibility

The account router requires the existing hosted workspace provider and MCP signing key. Revision `0012_account_agent_connections` adds agent_connection and agent_project_grant. The connection row stores a single digest. Existing project tokens, sessions, project credentials, spaces and records are outside this migration. The original `/api/mcp/{workspace_id}/{project_id}` endpoint continues using session-bound project tokens and the existing setup flow. Those tokens expire after at most eight hours or at session expiry. Legacy setup remains available separately.

Confirm the intended database and a restorable backup before a persistent upgrade. Coordinate the web and worker code with the migration since hosted startup checks the exact Alembic head. With the migration role run `python -m alembic upgrade 0012_account_agent_connections`. Add these privileges for the local restricted web role, using the equivalent runtime role in other environments.

```sql
GRANT SELECT, INSERT ON public.agent_connection TO memora_rollback_web;
GRANT UPDATE (revoked_at, connected_at, tool_count, last_operation_at)
  ON public.agent_connection TO memora_rollback_web;
GRANT SELECT, INSERT, DELETE ON public.agent_project_grant TO memora_rollback_web;
```

Keep the original signing and project-store keys. Verify initialization, discovery and scoped retrieval before retiring any legacy configuration. For application rollback use a schema-compatible build that retains the additive tables. Downgrade is guarded to protect records. The explicit offline restore invalidation procedure removes account connections alongside session credentials.

Run the local regression suite with `python -m pytest backend/tests`, `npm --prefix frontend run build` and Playwright with MEMORA_TEST_LOCAL_BACKEND enabled and MEMORA_TEST_PYTHON set to the virtual environment interpreter. The browser fixture uses disposable storage and simulated account responses. The backend gateway tests exercise real database permissions and HTTP handlers with a simulated provider.

## Client compatibility and status

See the [client support matrix](agent-client-support.md) for transport, credential compatibility, shared settings and localhost limitations. Open Manage access and switch the setup guide to use the same saved credential with another compatible host. The connection label records its original setup profile.

Created credentials remain pending until an authenticated initialize reply. Local setup and HTTP 401 reports are operator observations for the open management session. MEMORA cannot observe a private client configuration file or reliably attribute a failed bearer to a connection. The authenticated total uses live, unexpired grants with successful handshakes, independent of those observations. Discovery reports the gateway tool count. Per-project native catalogs may differ.

Registration retries with the same authenticated owner, setup profile and random secret digest resolve to the same connection, retaining its permissions and revocation state.
