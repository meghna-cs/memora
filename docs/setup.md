# Local setup

These instructions cover the loopback development app. Start it from the repository root. Install Python 3.12+ and Node 22.9+. For the hosted service profile, follow the [deployment guide](deployment.md).

## Credentials

Keep the existing root .env file. A new checkout can copy .env.example and set GENIFFY_API_KEY to a restricted key for GENIFFY_SPACE_ID. The configured MVP space is team_nova. Backend environment variables take precedence over .env. The dashboard displays only whether a credential is configured. Keep keys out of screenshots, source, and Git.

DATABASE_URL defaults to a repository-local SQLite file. FRONTEND_ORIGIN defaults to http://localhost:5173. The example host and port correspond to the loopback flags in the launch commands. Keep those ports for the default Vite proxy. Only the configured space can use the backend credential. Each coding agent uses its own restricted key through the native MCP endpoint.

## Backend profiles and database drivers

Keep `MEMORA_PROFILE=demo` for local development. It is the default for existing `.env` files. Apply migrations to the existing SQLite database before restarting the backend. Demo startup seeds the `memora` project only if absent. Its one Geniffy adapter uses `GENIFFY_SPACE_ID` and `GENIFFY_API_KEY`.

`MEMORA_PROFILE=service` uses a migrated schema and skips demo seeding and provider registration from the demo environment. Signed-in accounts can use `/app/workspaces` and its project pages in either profile. The legacy project routes still require the designated owner in the `demo` profile. Keep the existing Geniffy demo on loopback.

SQLite remains the default. Stop the backend and back up the existing SQLite file before running `alembic upgrade head`. The first revision adopts the legacy project and measurement tables. The second adds `app_user` and `user_session`. The third adds `workspace` and `workspace_membership` without moving existing projects. Use the normal database URL and run the migration once before starting application workers. For a process-only setup, set `MEMORA_LOAD_DOTENV=0` **in the process environment** and supply `DATABASE_URL` privately. This disables reading the root `.env`.

Revision `0004_workspace_projects` adds workspace project metadata and provider reservations. Existing demo projects stay in the legacy registry. Open a workspace to manage its projects. New projects display **Pending provisioning** until a dedicated remote Geniffy space and restricted credential can be verified. The demo key provisioning script targets `team_nova` and is separate from this workflow.

The online upgrade verifies legacy column types, keys, foreign keys, and indexes, including the unique constraint on `project.space`. It also rechecks schemas stamped by older versions of the baseline. SQLite connections enforce foreign keys. Online SQLite upgrades keep DDL and the revision update in one transaction so a failed upgrade from a clean schema can be retried after fixing the error.

If Alembic reports identity tables already present while `0002_identity` is pending, stop writes and preserve a backup of the current database. Restore a verified pre-`0002_identity` backup to a separate database and validate the upgrade there first. If the partial tables contain data that the backup lacks, have an operator reconcile the schema, rows, and revision before switching databases. The migration stops before altering those tables. Avoid dropping tables or stamping the revision to force it through.

To use PostgreSQL, install `backend/requirements-postgres.txt` in the backend virtual environment and supply `DATABASE_URL` privately. A plain `postgresql://` URL or the `postgres://` shorthand selects psycopg. Run the same migration command with that URL. The test suite exercises SQLite upgrades and renders fresh PostgreSQL migration SQL offline.

Settings displays a validated expiry when Geniffy returns one. Set the optional, non-secret `MEMORA_KEY_EXPIRES_ON` date if the owner has confirmed the expiry and Geniffy does not return it. MEMORA labels that value as operator-supplied.

## Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

## macOS and Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal run `npm --prefix frontend run dev`. Open http://localhost:5173 for the public homepage or http://localhost:5173/app for the local dashboard. The backend API specification is available at http://127.0.0.1:8000/docs.

The homepage requires only Vite. Registration, login, and the dashboard use the FastAPI proxy. To assign the legacy demo, register and sign in, then open `http://localhost:5173/api/auth/me` in that same browser. The service returns your account ID. Set `MEMORA_DEMO_OWNER_ID` to that ID in the backend process environment and restart FastAPI. Use only the ID of an account you control. Public registration, an email match, or a user ID sent in a request cannot grant demo access.

Vite preview rejects `/api` requests. For a hosted build, serve the frontend and proxy `/api` from the same HTTPS origin, set `FRONTEND_ORIGIN` to that exact origin, and use `MEMORA_PROFILE=service`. Serve non-API routes through the SPA fallback. Keep the existing data-bearing demo on loopback.

## Tests and build

- From the root, run `<venv-python> -m pytest backend/tests demo -q` for the offline suite.
- Run `npm run check` for the original proof's syntax checks, and `npm --prefix frontend run build` for the TypeScript check and production build.
- Run `npx playwright install chromium` from `frontend/` if a supported browser is not installed. Run `npx playwright test` there to check the dashboard and public build. Set `MEMORA_TEST_LOCAL_BACKEND=1` and `MEMORA_TEST_PYTHON` to your virtual-environment Python path to exercise real registration and demo access against disposable SQLite with no Geniffy credential.
- For an installed Chrome, set `MEMORA_BROWSER_CHANNEL=chrome`. The separate live browser test requires a completed demo run ID in `MEMORA_LIVE_UI`, the intended database, owner ID and Geniffy key in the test process environment, and `MEMORA_LIVE_EMAIL` and `MEMORA_LIVE_PASSWORD` for that demo owner. Keep the credentials out of source and logs. The browser test backend does not load `.env`.
- The [demo guide](demo.md) covers opt-in live writes and native MCP diagnostics.
## Workspace invitations

Workspace owners can invite members and admins, manage roles, revoke pending invitations, and transfer ownership. Admins can invite and remove ordinary members. Invitations expire after seven days and require the signed-in account matching the invited email.

For local development, set `MEMORA_DEV_INVITATION_LINKS=true` in the server environment before starting FastAPI. This setting is off by default and requires the demo profile with an HTTP loopback frontend origin. Copy the link from the successful invitation dialog and open it in a separate browser session for the invited account. The link is shown once and the token is sent to the API in the request body. Treat development links as secrets.

Service environments do not return invitation links. Invitation delivery by email is outside this phase. The dashboard uses `POST /api/invitations/accept` and `POST /api/invitations/decline` with the token in JSON. The compatibility paths containing a token are available only with development links enabled.

When updating a persistent installation, back up the database and run `alembic upgrade head` before starting the updated app.
