# MEMORA — The Collective Engineering Memory

Coding agents lose context between sessions. MEMORA gives software teams a shared place to retrieve earlier decisions, avoid failed approaches, and continue another agent's work. **Team nova** uses one Geniffy space, `team_nova`, through Studio1 Buildathon Path 2.

## Getting started

Use Python 3.12+ and Node.js 22.9+ with npm. Python 3.11.9 also passed the local checks. Keep the existing restricted credential in the root `.env` or your backend environment.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
npm --prefix frontend run dev
```

Open [the local dashboard](http://localhost:5173) or [FastAPI's interactive API reference](http://127.0.0.1:8000/docs). See the [setup guide](docs/setup.md) for macOS/Linux commands and browser tests.

## What you can do

- Search prior failures through **Dead-End Firewall**, or request a briefing and project context through **RepoMentor**.
- Save a structured handoff and update it when the receiving agent completes the work.
- Record decisions, conventions, review feedback, and incidents as searchable engineering memories.
- Use **Workflow Studio** for structured architecture decisions, repository runbooks, review patterns, and incident evidence. Each workflow searches its own labelled Geniffy sources.
- Browse Geniffy learned facts, correct or forget them through its API, and inspect its native Review queue.
- Compare actual Geniffy record counts and manual or automated benchmark measurements.

Dashboard retrieval telemetry records the operation, timing and success flag in SQLite. Query text and credentials remain outside that store. See the [redesign notes](docs/redesign.md) for the deletion and recall security changes.

## Architecture

```mermaid
flowchart LR
  UI["React · Vite · Tailwind"] --> API["FastAPI · Pydantic"]
  API --> DB["SQLAlchemy · SQLite metadata"]
  API --> G["Geniffy · team_nova"]
  A["Coding agent A"] -->|Native MCP| G
  B["Coding agent B"] -->|Native MCP| G
```

Each teammate configures their own project-scoped key. Follow the [Geniffy setup guide](docs/geniffy.md) for Codex and the dashboard Review setting, and [AGENTS.md](AGENTS.md) for the session workflow. The backend supports one scoped credential per launch. Keep it loopback-only for local team development and keep `.env` out of Git. [Architecture and trust boundaries](docs/architecture.md) · [Geniffy integration](docs/geniffy-integration.md)

## Evidence and demo

The existing Node verification and the Python demo exercise real Geniffy persistence. The Python demo uses two fresh processes with a single scoped key. A separate-credential two-agent demonstration is documented for teammates. The [demo guide](docs/demo.md) includes commands, recorded measurements, and presentation material. Use [implementation phases](docs/phases.md) to see current validation and manual steps.

For future work, add authenticated multi-user deployment, more backend space credentials, and optional GitHub history ingestion. Team contributions can be recorded through Git and assigned demo roles. This repository does not maintain a teammate roster.
