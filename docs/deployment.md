# Hosted MEMORA deployment

The first hosted release serves the React build and FastAPI from one HTTPS origin. Users can register, sign in, create workspaces and projects, and accept email invitations when delivery is configured. Workspace Geniffy targets are reserved locally. The worker stays stopped, projects show **Pending provisioning**, and the existing local demo stays separate.

## Hosting choice

- **Frontend and API** use one Docker web service on Render or another TLS-terminating container host. The root Dockerfile builds Vite and packages the assets with FastAPI. A single origin preserves host-only cookies, the exact Origin checks, and relative `/api` requests. Render Free is suitable for a small private pilot and sleeps when idle. Use an always-on plan for a public production service. [Render Docker](https://render.com/docs/docker) · [Free service limits](https://render.com/docs/free)
- **Database** can use Neon managed PostgreSQL. A free plan can serve a small pilot. Check the restore window and compute limits against your recovery requirements. The Docker image installs psycopg. [Neon plans](https://neon.com/docs/introduction/plans)
- **Vercel** is an optional split deployment later. It needs a same-origin external rewrite for `/api/:path*` before the SPA fallback, plus verified forwarding of the cookie and Origin. Use an eligible plan for your intended use. The single-service launch path requires no separate frontend host. [Vercel rewrites](https://vercel.com/docs/routing/rewrites) · [Vercel Hobby eligibility](https://vercel.com/docs/plans/hobby)
- **Worker** will run separately with its own credentials and database role once secret storage and staging verification are complete. The release image includes the worker module for that future process. Its default command starts FastAPI only.

## Configure the web service

Use a fresh database for each environment. Create separate roles for the migration operator and service. The service role needs application-table access and read access to `alembic_version`. Keep schema ownership and DDL with the migrator. Supply PostgreSQL credentials only through the host's private settings. For a remote connection use certificate and hostname verification, including `sslmode=verify-full` and a trusted root certificate configuration supported by your libpq. Use a direct verified connection for migrations. The application bounds its pool to five connections per process and sets a five-second pool wait and connect timeout. [PostgreSQL certificate verification](https://www.postgresql.org/docs/18/libpq-ssl.html)

| Variable | Web service setting |
|---|---|
| `FRONTEND_ORIGIN` | The exact public HTTPS origin, with no trailing slash or path. Use the same hostname for browsers and the platform health probe. |
| `DATABASE_URL` | Private SQLAlchemy PostgreSQL URL with `sslmode=verify-full`. |
| `PGSSLROOTCERT` | For the Docker image, set this to `/etc/ssl/certs/ca-certificates.crt` when the URL does not specify `sslrootcert`. A URL-level `sslrootcert` takes precedence. Use the trusted system bundle or an approved CA path inside the container. |
| `MEMORA_PROFILE` | The image defaults to the service profile. |
| `MEMORA_LOAD_DOTENV` | The image forces this off when starting Uvicorn. Set it to `0` in the operator process before running Alembic. |
| `MEMORA_WEB_DIST` | Leave the image default `/app/web` on Render. The container refuses a blank build path or database URL. For a non-container launch, point this at the Vite build directory. |
| `PORT` | The hosting platform supplies this. The container defaults to port 8000. |
| `MEMORA_INVITATION_FROM` | Optional verified sender address. Required for collaborator email. |
| `MEMORA_RESEND_API_KEY` | Optional sending-only key scoped to the verified domain. Configure this privately along with the sender. |
| `FORWARDED_ALLOW_IPS` | Configure only if the ingress documents the trusted proxy addresses. Keep arbitrary proxies out of this setting. |

Leave demo variables, Vault tokens, and the Geniffy account key out of the web service. PostgreSQL stores account/session and workspace data, plus provisioning metadata. The Geniffy memory architecture is preserved. Production serves secure host-only cookies exclusively over HTTPS. Keep ingress TLS enabled and redirect HTTP to HTTPS.

### Neon setup

1. Create a dedicated Neon pilot project or isolated branch with a fresh database. Use the same region as Render where possible. Keep the database owner or a designated DDL role for migrations. Create a separate, ordinary login role for FastAPI and keep both credentials private. Use Neon's **Connect** dialog to select the intended branch, database, and role. Select a direct endpoint for the pilot's migrator and single-instance web service. [Neon connection strings](https://neon.com/docs/connect/connect-from-any-app) · [Neon pooling](https://neon.com/docs/connect/connection-pooling)
2. Use the Neon hostname, set `sslmode=verify-full`, and configure a trusted CA. Use `sslrootcert=system` when supported by the installed libpq and OS trust store, or use a trusted CA bundle path valid inside the process. Preserve Neon's other compatible connection options. Put the migrator's URL in its own `DATABASE_URL` process variable and the restricted login's URL in Render's private environment. A successful migration with the owner does not establish that the web login can connect or use the schema. [libpq TLS options](https://www.postgresql.org/docs/current/libpq-connect.html)
3. Apply the migrations below before granting application-table permissions. In the dedicated pilot database, the schema owner can use the following grants if the application role is named `memora_web`. These tables need no sequence grants for the hosted workspace flows.

   ```sql
   GRANT USAGE ON SCHEMA public TO memora_web;
   GRANT SELECT, INSERT, UPDATE, DELETE ON
       public.app_user, public.user_session, public.workspace, public.workspace_membership,
       public.workspace_invitation, public.workspace_project, public.provisioning_job
       TO memora_web;
   GRANT SELECT ON public.alembic_version, public.project_credential TO memora_web;
   ```

   Ensure the login can connect to the selected database. Keep DDL rights and ownership with the migrator. Verify the web role by running the post-deploy pilot flow.

## Release and verify

1. Back up the target database or confirm it is new. In the migration operator's environment, set `MEMORA_LOAD_DOTENV=0` and verify that an explicit `DATABASE_URL` points to the pilot's direct Neon endpoint and migrator role. Do not run Alembic with an unset URL. Install the PostgreSQL requirements and run these commands from the repository root:

   ```sh
   python -m pip install -r backend/requirements-postgres.txt
   python -m alembic current
   python -m alembic upgrade head
   python -m alembic current
   ```

   Expect `0007_revocation_checkpoint (head)` for this release. Use one migration runner at a time. On a free web service, run migrations in the approved operator environment before starting the container. Startup validates the installed revision and never applies it automatically. [Render pre-deploy commands](https://render.com/docs/deploys)
2. In an environment with Docker, build the candidate with `docker build -t memora-pilot .`. On Render, choose **Web Service** with the **Docker** runtime, repository root as the build context, and the root `Dockerfile`. Keep the Docker Command override blank and automatic deploys off for the first pilot. Use one instance and set `FRONTEND_ORIGIN` to the selected Render HTTPS hostname. Configure `/api/ready` as the health check. It checks database connectivity and returns a generic 503 on failure. `/api/health` reports process liveness. Use one hostname for browsers and health checks. Confirm ingress strips spoofed forwarding headers and apply edge limits to signup, login, and invite submission before opening registration widely. [Render Docker](https://render.com/docs/docker) · [Render health checks](https://render.com/docs/health-checks)
3. Visit the HTTPS homepage, sign up and sign in, create a workspace and two projects, and reload a project deep link in the browser. Verify unauthenticated or cross-workspace requests are rejected. Confirm logout invalidates the session and the app has no demo access. The local Vite production preview remains static-only; use the hosted image for this check.
4. For collaborator email, verify your sending domain and disable link tracking for invitation messages. Invite a collaborator and have them open the email and sign in with the invited address, then verify their workspace and project access. The email provider accepting the submission does not guarantee delivery. If submission is uncertain, a workspace owner can revoke the pending invitation and create a new one. The hosted API leaves invitation creation unavailable when no sender is configured. Account registration does not yet verify the email address or support password recovery. Keep those limitations in mind when selecting the pilot audience. [Resend email API](https://resend.com/docs/api-reference/emails/send-email)

The container disables Uvicorn access logs. Use platform metrics and sanitized errors. Keep Authorization, Cookie and Set-Cookie headers, request and response bodies, email links, and database connection strings out of platform logs and tracing. A failed release can roll back to an image compatible with the applied schema. For an incompatible rollback, restore a verified backup to a separate database, verify it, and switch only after review. Avoid forcing an Alembic stamp or downgrading a live schema.

If startup reports database unavailability, look for the preceding `event=database_failure` log. The `stage` distinguishes connection establishment, schema inspection and revision lookup. The category, allowlisted exception types and recognized SQLSTATE are safe to share. For `tls_ca_unavailable`, check `PGSSLROOTCERT` and any URL override. For `tls_hostname_mismatch`, check the exact Neon hostname from Connect. For `tls_certificate_verification_failed`, check the trusted CA bundle without changing `sslmode=verify-full`. For `authentication_failed`, check the database user and password privately. `insufficient_privilege` at `revision_check` points to schema usage or the runtime role's access to `alembic_version`. `schema_missing` or `revision_mismatch` means to confirm the target database, search path and applied revision before considering a migration. Readiness still reports only its generic status to clients. [libpq connection options](https://www.postgresql.org/docs/17/libpq-connect.html)

If startup completes but Render reports an unhealthy service, keep the health check on `/api/ready`. Render sends internal HTTP requests after TLS termination and needs a successful response within five seconds. A `host_rejected` readiness log means to align `FRONTEND_ORIGIN` with the Host Render uses for the check. That is the service's `onrender.com` hostname when no custom domain is verified, or one of its verified custom domains otherwise. A `deadline_exceeded` entry identifies whether waiting for the database connection or the query used up MEMORA's three-second response budget. Database errors retain the safe `event=database_failure phase=readiness` details. [Render health checks](https://render.com/docs/health-checks)

## Local Docker smoke with the hosted TLS checks

For Windows Docker Desktop, run this from the repository root after `memora-pilot` and `postgres:16` are available locally:

```powershell
.\scripts\smoke-hosted-docker.ps1
```

The script contains the exact Docker commands. It uses `--pull=never`, a new internal Docker network, a temporary certificate volume, and a PostgreSQL data tmpfs. The PostgreSQL host name is `memora-smoke-pg`, which is also in the server certificate. The test client verifies it with `sslmode=verify-full`; PostgreSQL requires a disposable matching client certificate for TCP. Uvicorn serves HTTPS on `127.0.0.1:8443` inside the web container, and the probe trusts the temporary CA for that request. The script publishes no ports, installs no trust roots, and uses no host environment file. It removes its own containers, network, and certificate volume at exit.

The smoke test runs `alembic upgrade head` only against its disposable database, then checks HTTPS, database readiness, a frontend deep link, and a built asset. Use the regular Docker command and platform TLS for Render. The test's Uvicorn TLS arguments are only needed to exercise HTTPS directly in the isolated network.

Run `.\scripts\smoke-hosted-docker.ps1 -RenderProbe` to test Render's internal HTTP layout on port 10000. This mode uses the cached image's Docker command, mounts the current backend source read-only, retains verified PostgreSQL TLS and tests both an accepted and rejected probe Host.

## Deferred provisioning and credential storage

The launch requires no Vault instance and no live Geniffy calls. Keep the standalone provisioning worker stopped. The existing Vault implementation and the job, recovery, and rotation interfaces remain available for future work.

The proposed Vault-free replacement is **AWS Secrets Manager with KMS encryption** behind the existing `SecretStore` interface. Store one immutable secret per credential attempt/version and keep only its reference in PostgreSQL. Use workload identities with narrow, environment-specific policies. The future worker needs create/reconcile access and deletion only after Geniffy revocation confirmation. The runtime needs read-only access to restricted project credentials. Deliver the account-wide Geniffy key via a separate worker-only secret. This adapter and its identity policies are still to be implemented and verified. Until then, do not activate provisioning or store keys in PostgreSQL plaintext, browser storage, or deployment files. [AWS Secrets Manager encryption](https://docs.aws.amazon.com/secretsmanager/latest/userguide/security-encryption.html) · [Existing worker recovery design](provider-provisioning.md)
