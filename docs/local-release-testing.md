# Test the hosted dashboard locally

Use this checkout's Dockerfile to run the real FastAPI application and React bundle against a disposable PostgreSQL 16 database. The server binds to Windows loopback. PostgreSQL uses certificate-verified TLS and publishes no port. This setup creates no provider resources, never reads the root `.env`, and starts no worker.

## Install and start

From the repository root in VS Code PowerShell with Docker Desktop running:

```powershell
py -3.11 -m venv .venv  # Skip if the virtual environment is already installed.
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt -r backend/requirements-postgres.txt
npm --prefix frontend ci
docker pull postgres:16
docker build --platform linux/amd64 -t memora-dashboard-local:0009 .
.\scripts\smoke-hosted-docker.ps1 -ServeLocal -Image memora-dashboard-local:0009 -ExpectedRevision 0009_workspace_dashboard
```

The last command starts both the backend and the built frontend. Open `https://127.0.0.1:8443` and use `/api/health` and `/api/ready` on that same origin. The terminal prints the disposable CA's path. For API tests, use the Python check below, which verifies the local certificate and hostname without changing the Windows trust store. For interactive browser testing, use a test browser that trusts this specific disposable CA certificate or temporarily trust it in the current user's Windows certificate store after verifying its path. Remove that trust after testing. Keep the launcher terminal open. Pressing Enter stops this session and discards its temporary database. Existing local and production databases are outside this setup.

```powershell
$localCa = '<printed CA path>'
.\.venv\Scripts\python.exe -c "import ssl,sys,urllib.request as u; opener=u.build_opener(u.ProxyHandler({}),u.HTTPSHandler(context=ssl.create_default_context(cafile=sys.argv[1]))); print(opener.open('https://127.0.0.1:8443/api/ready',timeout=5).read().decode())" $localCa
```

For separate Uvicorn and Vite hot reload without hosted memory, open two fresh PowerShell terminals at the repository root. In the backend terminal, clear inherited application settings in that terminal only and create a new SQLite database in a uniquely named temporary directory:

```powershell
Get-ChildItem Env: | Where-Object Name -Match '^(MEMORA_|GENIFFY_|DATABASE_URL$)' |
    ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }
$localRoot = Join-Path $env:TEMP ('memora-dev-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $localRoot | Out-Null
$env:MEMORA_LOAD_DOTENV = '0'
$env:MEMORA_PROFILE = 'service'
$env:FRONTEND_ORIGIN = 'http://localhost:5173'
$env:DATABASE_URL = 'sqlite:///' + (Join-Path $localRoot 'workspace.db').Replace('\', '/')
.\.venv\Scripts\python.exe -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw 'Disposable SQLite initialization failed.' }
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In the frontend terminal:

```powershell
$env:MEMORA_VITE_EMPTY_ENV_DIR = Join-Path $env:TEMP ('memora-vite-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $env:MEMORA_VITE_EMPTY_ENV_DIR | Out-Null
$env:MEMORA_PROXY_PORT = '8000'
npm --prefix frontend run dev
```

Use `http://localhost:5173` for Vite and `http://127.0.0.1:8000/api/ready` for the backend probe. Use the Docker run above to exercise hosted memory wiring and PostgreSQL.

## Optional local memory settings

The app loads the repository root `.env` by default, unless the process sets `MEMORA_LOAD_DOTENV=0`. It does not auto-load `.env.local`. Make a local copy if one does not already exist:

```powershell
if (-not (Test-Path -LiteralPath '.env.local')) {
    Copy-Item -LiteralPath '.env.local.example' -Destination '.env.local'
}
.\scripts\smoke-hosted-docker.ps1 -ServeLocal -UseLocalMemorySettings -Image memora-dashboard-local:0009 -ExpectedRevision 0009_workspace_dashboard
```

The explicit switch validates the file and passes the permitted settings to the web container. Database URLs, provider operators, Vault/AWS credentials and activation flags are rejected by this loader. Type approved values into the ignored file in an editor. No values are required for the keyless workspace and project smoke test.

### Managed Geniffy on the existing disposable deployment

Use the managed Geniffy Docker stack at `https://127.0.0.1:8443` with the schema revision expected by its web and worker images. The legacy project centre uses `0011_agent_connections`. The account gateway requires `0012_account_agent_connections` and the [account connection grants](agent-connections.md). Match the migration to the local images. Apply that migration using the disposable database owner, and grant the local web role `UPDATE (tool_count, last_operation_at)` on `public.project_mcp_token` if it uses column-scoped grants. The stack serves the frontend and FastAPI on the same origin. It needs the local managed binding, the restricted worker TLS volume and the DPAPI project-store key.

Run these commands from the repository root. Put only the approved local Geniffy account key in the `GENIFFY_MASTER_API_KEY` assignment in the private `.env.local`. The disposable local queue checks the key's account-level access before processing jobs. If you configure an approved fingerprint or probe space, supply both. Hosted worker commands always require that independent configuration.

```powershell
pwsh -NoProfile -File .\scripts\start-local-geniffy-worker.ps1 -ProtectSettings
docker --host npipe:////./pipe/docker_engine build --pull=false -t memora-local-account:0012 .
pwsh -NoProfile -File .\scripts\start-local-geniffy-worker.ps1 -Activate
```

The worker reads its settings from the Git-ignored `.env.local` and privately loads the existing DPAPI key. Keep its terminal open to process new projects. Create projects through the existing dashboard. Projects created without a managed binding are excluded from this queue. To restart the web service on the same database, use:

```powershell
pwsh -NoProfile -File .\scripts\start-local-geniffy-worker.ps1 -RestartWeb
```

Use this workflow on the existing migrated stack. The generic `-UseLocalMemorySettings` web launcher rejects a file containing worker-only settings. Its disposable database also has a separate lifecycle from the running stack.

| Variable | Local value | Render web value |
|---|---|---|
| `DATABASE_URL` | Generated by the launcher for its disposable TLS database. | Private Neon URL for the restricted web role, using `sslmode=verify-full`. Never use the migration-owner DSN here. |
| `FRONTEND_ORIGIN` | Launcher sets `https://127.0.0.1:8443`. | Exact external HTTPS origin, with no trailing slash or path. |
| `MEMORA_PROFILE`, `MEMORA_LOAD_DOTENV`, `MEMORA_WEB_DIST` | `service`, `0`, `/app/web` for the hosted test. | Same effective values, supplied by the Dockerfile. |
| `PORT` | Local launcher sets Uvicorn's TLS port explicitly. | Render injects the port, and the Docker command honors it. |
| `PGSSLROOTCERT` | Unneeded because the local DSN specifies the disposable CA. | `/etc/ssl/certs/ca-certificates.crt` when using the image's system bundle and no URL-level `sslrootcert`. |
| `MEMORA_WORKSPACE_MEMORY_STORE` | `render-env` by default. Change to `postgres-encrypted` only to test that mode. | `postgres-encrypted` for the universal deployment. `render-env` is valid for a manual-key-only service. |
| `MEMORA_PROJECT_STORE_KEY` | Dedicated local base64url encoding of 32 random bytes, required for the encrypted mode. | Preserve the existing production key. The web service and any future authorized worker using the same ciphertext must use the same key. |
| `MEMORA_PROJECT_KEY_<CREDENTIAL_UUID_HEX_UPPERCASE>` | Restricted Geniffy key explicitly approved for a dedicated local test project. The variable suffix is the **credential** UUID. The database also needs a matching manual registration. | Preserve the exact existing variables needed by manually registered projects, including MEMORA Core. |
| `MEMORA_MCP_SIGNING_KEY` | Optional independent local signing key for the hosted relay. | Independent private signing key where hosted Codex MCP is enabled. The per-project Codex connection token stays in the Codex process. |
| `MEMORA_INVITATION_FROM`, `MEMORA_RESEND_API_KEY` | Omit from this isolated launcher. | Both or neither. A verified sending address and its private Resend credential enable invitation delivery. |
| `MEMORA_VAULT_ADDR`, `MEMORA_VAULT_MOUNT`, `MEMORA_VAULT_RUNTIME_TOKEN` | Omit. | Optional only for deployments with existing Vault-managed credentials to read. |

`GENIFFY_API_KEY`, `GENIFFY_SPACE_ID`, `MEMORA_KEY_EXPIRES_ON`, `MEMORA_DEMO_OWNER_ID` and `MEMORA_DEV_INVITATION_LINKS` belong to the legacy demo. `MEMORA_HACKATHON_DEMO` and `MEMORA_HACKATHON_PROJECT_KEYS_JSON` belong to the isolated SQLite hackathon workflow. `MEMORA_PROXY_PORT` and `MEMORA_VITE_EMPTY_ENV_DIR` are Vite development/test settings. `BACKEND_HOST` and `BACKEND_PORT` are obsolete example entries; Uvicorn receives host and port as command arguments.

`MEMORA_GENIFFY_OPERATOR_KEY`, `MEMORA_SECRET_STORE`, `MEMORA_PROVISIONING_ENV`, `MEMORA_AUTO_PROVISION`, the `MEMORA_AUTO_DATABASE_*` and `MEMORA_STAGING_*` settings, and worker Vault/AWS settings belong to the separate [operator runbook](provider-provisioning.md). Leave the worker stopped for this release. The web process rejects the Geniffy operator key and Vault worker token.

The automatic worker approval reads `MEMORA_AUTO_DATABASE_ID`, `MEMORA_AUTO_DATABASE_HOST`, `MEMORA_AUTO_DATABASE_NAME` and `MEMORA_AUTO_DATABASE_ROLE`. The explicit staging gate reads `MEMORA_STAGING_JOB_ID`, `MEMORA_STAGING_WORKSPACE_ID`, `MEMORA_STAGING_PROJECT_ID`, `MEMORA_STAGING_DATABASE_ID`, `MEMORA_STAGING_DATABASE_HOST`, `MEMORA_STAGING_DATABASE_NAME` and `MEMORA_STAGING_DATABASE_ROLE`. Vault's worker write credential is `MEMORA_VAULT_WORKER_TOKEN`. The optional AWS staging adapter uses `AWS_REGION`, `MEMORA_AWS_SECRET_PREFIX`, `MEMORA_AWS_KMS_KEY_ARN` and the SDK workload credential chain. None of these belongs in the local file.

For tests, `MEMORA_TEST_LOCAL_BACKEND` enables the disposable browser backend, `MEMORA_TEST_PYTHON` selects its Python interpreter and `MEMORA_BROWSER_CHANNEL` selects an installed browser. Leave `MEMORA_LIVE_UI`, `MEMORA_LIVE_EMAIL`, `MEMORA_LIVE_PASSWORD` and `MEMORA_LIVE_RECEIVER` unset for offline regression runs. `LOCALAPPDATA` identifies the Windows test data root used by the separate hackathon workflow, and `MEMORA_DEMO_ASSET_DIR` is for the benchmark fixture.

## Existing services and release boundary

The `0009` application checks the exact migration head at startup. Its project listings and authorization also query `workspace_project_grant`, which is absent at `0008`. PostgreSQL login to the old database alone cannot make this checkout compatible. MEMORA login creates a server-side session, and browser search records a retrieval timing, so use a disposable app/database for those workflows.

For existing production data while the database remains at `0008`, keep using the already deployed compatible application. Any separately approved direct SQL inspection should use a restricted read login and a read-only transaction. A realistic next-release rehearsal with existing records needs an approved isolated copy at `0009` and a review of Geniffy links before enabling provider calls. Never run the local launcher's migration against Neon. Real Geniffy writes and review decisions require a separately approved test project and restricted key.

To repeat the Render-style verification against the exact built image:

```powershell
.\scripts\smoke-hosted-docker.ps1 -RenderProbe -Image memora-dashboard-local:0009 `
    -StartingRevision 0008_project_memory_access -ExpectedRevision 0009_workspace_dashboard
```

For tomorrow's release, review the exact tested source and publish it to GitHub only after approval. Keep Render Auto-Deploy off. Confirm a restore point and an access-aware `0009` recovery path, pause production writes and workers, apply the migration and the reviewed restricted grants, and then manually deploy the approved commit. Verify readiness, login, Core memory reads and an unrelated account's denied project access before reopening traffic. The [0009 runbook](workspace-dashboard-release.md) contains the SQL grants and rollback boundary.
