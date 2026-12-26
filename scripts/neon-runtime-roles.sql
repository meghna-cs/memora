\set ON_ERROR_STOP on
\getenv web_bootstrap MEMORA_NEON_WEB_BOOTSTRAP_PASSWORD
\getenv worker_bootstrap MEMORA_NEON_WORKER_BOOTSTRAP_PASSWORD
BEGIN;

-- Run as the schema owner after migration. Pass MEMORA_AUTO_DATABASE_NAME as -v database_name=...
\ir neon-verify-empty.sql

CREATE ROLE memora_web NOLOGIN NOINHERIT NOCREATEDB NOCREATEROLE PASSWORD :'web_bootstrap';
CREATE ROLE memora_worker NOLOGIN NOINHERIT NOCREATEDB NOCREATEROLE PASSWORD :'worker_bootstrap';
\unset web_bootstrap
\unset worker_bootstrap

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO memora_web, memora_worker', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO memora_web, memora_worker;

GRANT SELECT ON public.alembic_version, public.project_secret, public.project_credential TO memora_web;
GRANT SELECT, INSERT ON public.app_user, public.workspace, public.workspace_membership,
    public.workspace_invitation, public.workspace_project, public.provisioning_job,
    public.workspace_benchmark, public.workspace_retrieval TO memora_web;
GRANT SELECT, INSERT, DELETE ON public.user_session, public.workspace_project_grant,
    public.agent_project_grant TO memora_web;
GRANT DELETE ON public.workspace_membership TO memora_web;
GRANT UPDATE (password_hash, updated_at) ON public.app_user TO memora_web;
GRANT UPDATE (name, updated_at) ON public.workspace TO memora_web;
GRANT UPDATE (role, owner_workspace_id) ON public.workspace_membership TO memora_web;
GRANT UPDATE (status, invited_user_id, accepted_at, declined_at, revoked_at) ON public.workspace_invitation TO memora_web;
GRANT UPDATE (name, repository_url, archived_at, updated_at) ON public.workspace_project TO memora_web;
GRANT SELECT, INSERT ON public.project_mcp_token, public.agent_connection TO memora_web;
GRANT UPDATE (revoked_at, connected_at, tool_count, last_operation_at) ON public.project_mcp_token TO memora_web;
GRANT UPDATE (revoked_at, connected_at, tool_count, last_operation_at) ON public.agent_connection TO memora_web;

GRANT SELECT ON public.alembic_version, public.workspace, public.workspace_project,
    public.provisioning_job, public.project_credential TO memora_worker;
-- PostgreSQL requires UPDATE on at least one column for the worker's project row locks.
GRANT UPDATE (updated_at) ON public.workspace_project TO memora_worker;
GRANT INSERT ON public.provisioning_job, public.project_credential TO memora_worker;
GRANT UPDATE (status, phase, attempt_number, attempt_id, provider_key_name, secret_backend,
    last_error_code, last_error_message, provider_request_id, revoked_key_id, requested_expiry,
    started_at, updated_at, completed_at, available_at, lease_token, lease_until, failure_count)
    ON public.provisioning_job TO memora_worker;
GRANT UPDATE (status, revoked_at) ON public.project_credential TO memora_worker;
GRANT SELECT, INSERT, DELETE ON public.project_secret TO memora_worker;

SELECT format('COMMENT ON DATABASE %I IS %L', current_database(), 'memora:auto:' || :'database_id'::uuid) \gexec
COMMIT;
