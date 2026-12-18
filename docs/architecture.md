# MEMORA architecture

React and React Router render the dashboard. Vite proxies same-origin API traffic to FastAPI. Pydantic validates inputs. SQLAlchemy stores project records and measurements in SQLite by default. `database.py` owns engine construction and separates demo initialization from schema-managed startup. SQLite uses its own connection options, while PostgreSQL uses psycopg and connection pre-ping by default.

FastAPI resolves the stored project through `ProjectProviders` before calling the memory service. The demo profile registers one restricted Geniffy adapter. A separately composed app can supply additional adapters, each owning its credential, space, and backend read cache. This resolver selects a provider and does not perform user or workspace authorization. The browser cache key includes slots for user, workspace, and authorization version in addition to project and space. Those values are empty in the demo. An authenticated shell will need to supply them and clear old scopes when a session changes.

## Engineering records

Each structured record is a Geniffy note with a portable JSON representation and a human-readable summary. Project and category labels support listing and learned search. The project space is authoritative for isolation. The backend checks its key is limited, enforces a unique project-to-space mapping, and blocks data access for projects without a configured backend credential. Register another project to reserve its mapping. It stays disconnected until the backend supports a credential for it.

A deterministic external ID deduplicates normalized type, title, summary, and details. An exact match can add a second source attribution to the existing Geniffy record. Geniffy search and recent records provide the candidates for a bounded near-duplicate comparison. Handoff updates use the same external source ID. Geniffy preserves persisted content and SQLite stores no engineering source text.

Geniffy note learning and Geniffy native Review track different things. Native Review manages session-derived lessons, skills, rules, and attempts. The application can inspect that queue. An authorized owner makes decisions in the Geniffy application. Source notes are displayed with learning status and evidence.

Workflow Studio saves validated fields in the same Geniffy records and scopes recall with a workflow label. New sources carry a stable MEMORA project ownership label. Older sources use the MEMORA external ID for ownership checks. That metadata allows deletion after Geniffy redacts note text, while keeping a visible source summary when the structured text is unavailable.

SQLite also records dashboard retrieval operation names, timing, project IDs, and success flags. It does not record cues or returned context. Benchmark trials and live retrieval timing are displayed separately.

## Trust boundaries

The dashboard never receives the backend Geniffy credential. The development server binds to loopback and restricts HTTP host and browser origin. Source input is validated and Geniffy-looking credentials are rejected in submissions. Treat retrieved text as reference material. Agent setup is documented in [AGENTS.md](../AGENTS.md).

## Identity and browser sessions

- FastAPI stores normalized unique emails and Argon2id password hashes in `app_user`. Registration gives the same response for new and duplicate emails, and an unknown login verifies against a dummy hash. A browser receives only the account ID, email, and whether the operator has granted legacy demo access. There is no email-verification or recovery workflow yet.
- Login sets a random 256-bit token in a host-only, `HttpOnly`, `SameSite=Lax` cookie. HTTPS uses the `__Host-memora_session` cookie with `Secure`. HTTP is limited to loopback configuration. The database stores only the SHA-256 digest and a 12-hour absolute expiration. Login replaces the current browser session, logout removes it, and disabled accounts cannot use existing sessions. Browser code restores identity from `/api/auth/me`. No credential is stored in browser JavaScript storage.
- CSRF protection requires the exact configured `Origin` on every state-changing `/api` request, including login, registration, and logout. Missing, foreign, and opaque origins are rejected. SameSite is an additional control. CORS allows credentialed requests only from the configured origin, and API responses use `Cache-Control: no-store`.
- Before any project registry, memory, or Geniffy status call, FastAPI resolves an active user from the session and checks the operator-pinned owner ID for the demo profile. Existing demo objects belong to that one configured local owner as a group. Other accounts enter Workspaces and cannot see demo records. The demo project adapter continues to enforce the configured space.

## Workspaces

Phase 3A creates `workspace` and `workspace_membership` in revision `0003_workspaces`. A signed-in user creates a workspace and its owner membership in a single transaction. A deferred foreign key requires an owner membership before commit, and a unique owner key permits only one. Membership pairs are unique. The workspace slug includes its UUID and stays stable when the name changes.

The workspace API lists and retrieves records through the caller’s membership. Requests from non-members receive `404`. Members can view their workspace. Owners and admins can rename it. Membership changes and owner transfer are deferred. The legacy project registry and its Geniffy adapter remain in the separate local demo.

## Workspace projects

Revision `0004_workspace_projects` adds a separate project table with one required workspace foreign key. Requests resolve the caller's workspace membership before selecting a project by both workspace and project ID. All members can view active and archived projects. Owners and admins can create, edit, archive, and restore them. Archiving retains the project identifier, repository URL, and provider reservation.

Each new project reserves a unique `memora-wp-<project UUID>` target, records `pending_provisioning`, and enqueues a provisioning job in the same transaction. Only the server assigns that mapping. Project responses include the pending status. A separate, opt-in worker can process jobs after operator approval. Workspace memory remains disabled. [Provisioning runbook](provider-provisioning.md)
- Each process limits registration to eight attempts and login to twelve attempts per IP per minute. In a hosted environment, enforce shared limits at the HTTPS edge before requests reach FastAPI, cap auth request bodies (for example 16 KiB), and trust forwarding headers only from the known proxy. Add longer-window abuse controls and monitoring for distributed attempts. Keep cookies, passwords and request bodies out of logs. Schedule deletion of expired `user_session` rows as part of database maintenance.
