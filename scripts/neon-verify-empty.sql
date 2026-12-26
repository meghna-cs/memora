\set ON_ERROR_STOP on

-- Pass the approved name from MEMORA_AUTO_DATABASE_NAME as -v database_name=...
SELECT current_database() = :'database_name' AND current_user = 'neondb_owner'
    AND session_user = current_user AS approved_target \gset
\if :approved_target
\else
    DO $$ BEGIN RAISE EXCEPTION 'Expected the approved Neon database and owner role'; END $$;
\endif

DO $$
DECLARE
    relation text;
    has_rows boolean;
BEGIN
    IF (SELECT array_agg(version_num) FROM public.alembic_version)
        IS DISTINCT FROM ARRAY['0012_account_agent_connections']::varchar[] THEN
        RAISE EXCEPTION 'Unexpected MEMORA Alembic revision';
    END IF;
    FOREACH relation IN ARRAY ARRAY[
        'project', 'benchmark', 'retrieval', 'app_user', 'user_session', 'workspace',
        'workspace_membership', 'workspace_invitation', 'workspace_project', 'workspace_project_grant',
        'workspace_benchmark', 'workspace_retrieval', 'provisioning_job', 'project_credential',
        'project_secret', 'project_mcp_token', 'agent_connection', 'agent_project_grant'
    ] LOOP
        EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I)', relation) INTO has_rows;
        IF has_rows THEN
            RAISE EXCEPTION 'Expected an empty application table: %', relation;
        END IF;
    END LOOP;
END $$;

SELECT '0012_account_agent_connections' AS revision, 18 AS empty_application_tables;
