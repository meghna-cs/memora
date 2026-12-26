# MEMORA

MEMORA gives software teams and their coding agents a shared engineering memory. Save verified fixes, architecture decisions, and handoffs in a project, then retrieve them from the dashboard or an MCP client. Each workspace project has its own Geniffy space and restricted credential.

MEMORA began as a Studio1 Buildathon project. The original team demonstration and its native Geniffy setup are documented in the [buildathon runbook](docs/hackathon-demo.md).

## Use hosted MEMORA

1. Open [MEMORA](https://memora-9uiu.onrender.com) and sign in. Registration availability depends on the deployment's signup policy.
2. Open **Workspaces** and create or join a workspace. A workspace owner or admin can create a project when project creation is open.
3. When the project shows **Project memory ready**, open it to save an engineering record and search its memory.
4. Open **Agent Connections** from the sidebar, choose a client, and grant only the projects it needs. [Connect an agent](docs/agent-connections.md)

## Documentation

| Guide | Use it for |
| --- | --- |
| [Local setup](docs/setup.md) | Develop with FastAPI, Vite, and SQLite. |
| [Hosted-style local testing](docs/local-release-testing.md) | Test the Docker image with disposable PostgreSQL and verified TLS. |
| [Hosted deployment](docs/deployment.md) | Configure Render, PostgreSQL roles, signup gates, and the provisioning worker. |
| [Architecture](docs/architecture.md) | Understand memory storage, access boundaries, and credential flow. |
| [Agent connections](docs/agent-connections.md) · [Client support](docs/agent-client-support.md) | Connect MCP clients, manage grants, and troubleshoot access. |
| [Provider provisioning](docs/provider-provisioning.md) | Diagnose jobs, recover leases, and reconcile uncertain credential issuance. |

## Develop from a fresh clone

To exercise the hosted workspace dashboard and its production Docker build on this machine, use the [isolated local PostgreSQL setup](docs/local-release-testing.md). It runs both the backend and frontend without using your existing database or Geniffy credentials.

Install Git, Python 3.12 or later, and Node.js 22.9 or later with npm. The project has also been tested with Python 3.11.9 on Windows.

```sh
git clone https://github.com/meghna-cs/memora.git
cd memora
```

Run the remaining commands from the repository root, including commands in a second terminal.

### 1. Install dependencies and create your local configuration

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

**macOS and Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
test -e .env || cp .env.example .env
```

### 2. Optionally connect the local Geniffy demo

The dashboard and offline checks can start with the sample configuration. Reading or writing real engineering memory requires a Geniffy key limited to the exact space configured below.

| Root `.env` setting | What to configure |
| --- | --- |
| `GENIFFY_API_KEY` | Your own restricted Geniffy key. Add it privately in `.env` or supply it through the backend process environment. |
| `GENIFFY_SPACE_ID` | `team_nova` for team nova. If you are trying MEMORA independently, use a Geniffy space you control and a key restricted to that space. |
| `MEMORA_KEY_EXPIRES_ON` | Optional expiry date, in `YYYY-MM-DD`, if your key owner has confirmed it. The dashboard labels this as operator-supplied when Geniffy does not provide its own expiry. |
| `FRONTEND_ORIGIN` | Keep `http://localhost:5173` for the commands below. |
| `DATABASE_URL` | Keep `sqlite:///./memora.db` for a local installation. The backend creates the database and default MEMORA project on startup. |

For `team_nova`, ask the team owner for your own restricted key through an approved secret-sharing channel. The setup guide covers owner provisioning and native MCP access. Keep the Team key with its holder and keep the restricted key in your private configuration. Git ignores `.env` and the local database. Environment variables already set in your terminal take precedence over `.env`. [Geniffy setup guide](docs/geniffy.md)

### 3. Start the backend and dashboard

In the first terminal, start FastAPI using the command for your platform.

```powershell
# Windows PowerShell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

```sh
# macOS and Linux
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, start Vite.

```sh
npm --prefix frontend run dev
```

Open the [homepage](http://localhost:5173), [create an account](http://localhost:5173/signup), and sign in. Use [Workspaces](http://localhost:5173/app/workspaces) to create or open a workspace. The existing Geniffy-backed demo stays separate and requires an operator-assigned `MEMORA_DEMO_OWNER_ID`. Follow the [local setup and demo assignment steps](docs/setup.md). For diagnostics, use the [health endpoint](http://127.0.0.1:8000/api/health) or [interactive API reference](http://127.0.0.1:8000/docs).

`npm --prefix frontend run build` produces the public pages and authenticated app. Vite preview serves static assets and does not proxy `/api`. Use the loopback Vite development server for a full local session. The deployment image serves the built frontend and API from one HTTPS origin. [Deployment guide](docs/deployment.md)

### 4. Verify or demo the integration

- **Verify persistence.** With a restricted `team_nova` key configured, run `npm run geniffy:proof`. It saves one synthetic note to the shared space, waits for learning, and retrieves the expected learned fact from a fresh Node process. The note remains in Geniffy. `npm run geniffy:read -- YOUR_RUN_ID` repeats the read with the printed ID. The proof is specifically scoped to `team_nova`. [Proof walkthrough](docs/geniffy.md#run-the-live-proof-after-provisioning)
- **Try a dashboard workflow.** In **Memory Explorer**, choose **Add record** and submit an approved test record. Check its learning status, then use **Learned facts** or the recall form to retrieve what Geniffy learned. In **Agent Handoffs**, save the remaining work and mark it complete from the handoff detail when the receiving agent finishes.
- **Connect coding agents.** Each teammate connects an agent to Geniffy's native MCP server using their own restricted key. The receiving agent can start a fresh session with `briefing` and `search` to recover the work. A repeatable Python demo writes a failed approach, verified fix, and handoff, then verifies the fix in a fresh process. [Agent workflow](AGENTS.md) · [Live demo](docs/demo.md)

## What MEMORA does

| Feature | Where to use it |
| --- | --- |
| **Dead-End Firewall** | Use the recall form in Memory Explorer to look up prior failures and verified alternatives before retrying an approach. |
| **Agent Handoff OS** | Use Agent Handoffs to record progress, failed attempts, blockers, and next steps, then update or complete the handoff. |
| **Architecture Guardian** | Use Workflow Studio to record design decisions, alternatives, trade-offs, and consequences. |
| **ReviewDNA** | Capture recurring review findings and verification steps in Workflow Studio. Workspace owners and admins can review queue entries and findings in MEMORA when Geniffy allows decisions with the project credential. |
| **RepoMentor** | Save and retrieve repository entry points, owners, runbook steps, and verification commands in Workflow Studio. |
| **IncidentMemory** | Capture symptoms, root causes, resolutions, and prevention steps in Workflow Studio. |
| **Agent connections** | Connect coding agents through the account MCP gateway and grant access to selected projects. |

Memory Explorer distinguishes application records from the facts Geniffy learns from them. A source can be deleted, and a learned fact can be corrected or forgotten. Analytics shows actual category counts and retrieval measurements. Benchmark results label manual runs and automated fixture runs separately. [Demo and measurement methodology](docs/demo.md)

## How it works

```mermaid
flowchart LR
  UI[React dashboard] -->|Same-origin API| API[FastAPI]
  A[Coding agents] -->|Account MCP| API
  API -->|Restricted project credential| G[Geniffy project space]
  API --> DB[PostgreSQL]
  W[Provisioning worker] -->|Jobs and encrypted project credentials| DB
  W -->|Provisioning credential| G
```

- **Geniffy** stores engineering records, learned facts, and shared agent memory. FastAPI scopes access to the configured project space and keeps the credential on the server.
- **PostgreSQL** stores accounts, sessions, workspace access, provisioning jobs, agent grants, and encrypted project credentials. The loopback development profile uses SQLite.
- **React and FastAPI** reuse reads in memory. The dashboard keeps data from visited views as you navigate. Use the refresh buttons or reload the browser to fetch updates. Saves update the affected views. FastAPI shares overlapping source reads and uses source metadata for Overview and category counts.

In the hosted service, a separate worker provisions project spaces and issues restricted credentials. The web service and MCP gateway use those restricted credentials. Keep the Vite and FastAPI development servers on loopback. [Architecture and trust boundaries](docs/architecture.md)

## Tests and build

The [local hackathon runbook](docs/hackathon-demo.md) covers workspace memory in a dedicated Geniffy Personal account, including the disposable database, restricted key validation, agent setup, and cleanup.

From the repository root, run the Python tests and the Node proof syntax check. Use `.venv/bin/python` in place of the Windows executable on macOS and Linux.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests demo -q
npm run check
npm --prefix frontend run check
npm --prefix frontend run build
```

For the browser suite, use a separate terminal in `frontend/`.

```sh
cd frontend
npx playwright install chromium
npm test
```

The default Python and browser suites run without Geniffy credentials. The live browser test is opt-in and uses a completed demo run ID. [Browser test options](docs/setup.md#tests-and-build)

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Dashboard loads but reports API errors | Confirm that the backend health endpoint responds on `127.0.0.1:8000` and that Vite is running at `localhost:5173`. Start both from the repository root. |
| Port 8000 or 5173 is already in use | Stop the earlier development server, or choose different ports. If you change the backend port, set `MEMORA_PROXY_PORT` in the Vite terminal to match. If you change the Vite port, pass `-- --port <port>` to the Vite npm command and set `FRONTEND_ORIGIN` for FastAPI to match. |
| Geniffy is unavailable | Check that `.env` is in the repository root, the key is still valid and limited to the configured space, and your shell is using the intended credential. Restart FastAPI after changing `.env`. |
| The record is visible but recall misses it | Check the source's learning status in Memory Explorer. Saving a record and learning facts from it happen separately. |

[Detailed setup](docs/setup.md) · [Geniffy and native MCP](docs/geniffy.md) · [Implementation phases](docs/phases.md)
