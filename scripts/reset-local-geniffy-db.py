"""Reset the existing tmpfs MEMORA development schema after Docker target checks."""
import os
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from backend.app.database import create_database_engine
from backend.app.models import Base


engine = create_database_engine(
    "postgresql://memora_smoke@memora-smoke-pg/memora_smoke"
    "?sslmode=verify-full&sslrootcert=/smoke-tls/ca.crt"
    "&sslcert=/smoke-tls/client.crt&sslkey=/smoke-tls/client.key"
)
stage = "database identity"
try:
    with engine.begin() as db:
        identity = db.exec_driver_sql("""
            SELECT current_database(), current_user,
                   pg_catalog.shobj_description(oid, 'pg_database')
            FROM pg_catalog.pg_database WHERE datname=current_database()
        """).one()
        if (tuple(identity) != ("memora_smoke", "memora_smoke", "memora:staging:b08643a2-3256-4bea-8ca7-db1041aa0639")
                or db.connection.driver_connection.pgconn.ssl_in_use is not True):
            raise RuntimeError("Disposable target verification failed.")
        stage = "schema inventory"
        catalog = inspect(db)
        if (set(catalog.get_schema_names()) - {"public", "information_schema", "pg_catalog"}
                or set(catalog.get_table_names(schema="public")) - (set(Base.metadata.tables) | {"alembic_version"})
                or db.exec_driver_sql("SELECT version_num FROM public.alembic_version").scalar_one()
                not in {"0010_managed_geniffy_binding", "0011_agent_connections"}):
            raise RuntimeError("Unexpected schema or revision.")
        stage = "restricted role grants"
        grants = db.execute(text("""
            SELECT format('GRANT %s ON %s public.%I TO %I', a.privilege_type,
                          CASE WHEN c.relkind='S' THEN 'SEQUENCE' ELSE 'TABLE' END, c.relname, r.rolname)
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            CROSS JOIN LATERAL aclexplode(c.relacl) a JOIN pg_roles r ON r.oid=a.grantee
            WHERE n.nspname='public' AND c.relkind IN ('r','p','S') AND r.rolname='memora_rollback_web'
            UNION ALL
            SELECT format('GRANT %s (%I) ON TABLE public.%I TO %I', a.privilege_type, col.attname, c.relname, r.rolname)
            FROM pg_attribute col JOIN pg_class c ON c.oid=col.attrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace
            CROSS JOIN LATERAL aclexplode(col.attacl) a JOIN pg_roles r ON r.oid=a.grantee
            WHERE n.nspname='public' AND r.rolname='memora_rollback_web'
        """)).scalars().all()
        if not grants:
            raise RuntimeError("Existing restricted role grants are required.")
        if os.environ.get("MEMORA_LOCAL_RESET") == "1":
            stage = "schema reset and Alembic upgrade"
            db.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            db.exec_driver_sql("DROP SCHEMA public CASCADE")
            db.exec_driver_sql("CREATE SCHEMA public")
            db.exec_driver_sql("GRANT USAGE ON SCHEMA public TO memora_rollback_web")
            config = Config("alembic.ini", attributes={"connection": db})
            command.upgrade(config, "head")
            stage = "restore grants and verify empty tables"
            for grant in grants:
                db.exec_driver_sql(grant)
            db.exec_driver_sql("""
                GRANT UPDATE (tool_count, last_operation_at)
                ON public.project_mcp_token TO memora_rollback_web
            """)
            if (db.exec_driver_sql("SELECT version_num FROM public.alembic_version").scalar_one()
                    != "0011_agent_connections"
                    or set(inspect(db).get_table_names(schema="public")) != {*Base.metadata.tables, "alembic_version"}):
                raise RuntimeError("Fresh schema verification failed.")
            for table in Base.metadata.sorted_tables:
                if db.execute(text(f'SELECT count(*) FROM public."{table.name}"')).scalar_one():
                    raise RuntimeError("Fresh schema includes existing application rows.")
except Exception as error:
    driver = getattr(error, "orig", None)
    state = getattr(driver, "sqlstate", None)
    print(f"Disposable database check failed at {stage} ({type(error).__name__}, SQLSTATE {state}).",
          file=sys.stderr)
    sys.exit(1)
finally:
    engine.dispose()

print("Disposable database identity, TLS, schema and restricted grants verified.")
