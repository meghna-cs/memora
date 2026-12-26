\set ON_ERROR_STOP on
BEGIN;

-- Pass the independently verified database_name and database_id via psql -v.
SELECT current_database() = :'database_name' AND session_user = 'neondb_owner'
    AND current_user = 'neondb_owner' AND pg_get_userbyid(d.datdba) = current_user
    AND shobj_description(d.oid, 'pg_database') = 'memora:auto:' || :'database_id'::uuid
    AND (SELECT array_agg(version_num) FROM public.alembic_version)
        = ARRAY['0012_account_agent_connections']::varchar[] AS approved_target
FROM pg_database d WHERE d.datname = current_database() \gset
\if :approved_target
    GRANT UPDATE (password_hash, updated_at) ON public.app_user TO memora_web;
\else
    DO $$ BEGIN RAISE EXCEPTION 'Expected the approved Neon database, owner, marker and revision'; END $$;
\endif
COMMIT;
