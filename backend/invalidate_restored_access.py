"""Invalidate browser sessions and MCP tokens on an isolated restored database."""

import argparse
import os
import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from backend.app.database import create_database_engine, initialize_database
from backend.app.project_mcp import invalidate_restored_access


def main(argv=None, env=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-host", required=True)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--confirm-offline-restore", action="store_true",
                        help="Confirm the target is a restored PostgreSQL database with ingress and writers stopped.")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    if not args.confirm_offline_restore:
        parser.error("Confirm the restored target is offline before invalidating access.")
    try:
        target = make_url(env.get("DATABASE_URL", ""))
    except (ArgumentError, ValueError):
        parser.error("Set DATABASE_URL to the restored PostgreSQL database.")
    if (target.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
            or (target.host, target.database) != (args.expected_host, args.expected_database)
            or not target.host or any(char in target.host for char in ",/ ")
            or not target.username or target.query.get("sslmode") != "verify-full"
            or set(target.query) - {"sslmode", "sslrootcert", "channel_binding", "sslcert", "sslkey"}
            or any(env.get(name) for name in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"))):
        parser.error("Use the approved direct PostgreSQL host and database with verify-full and no connection overrides.")
    try:
        engine = create_database_engine(env["DATABASE_URL"])
        try:
            initialize_database(engine, require_revision=True)
            with engine.begin() as connection:
                if (connection.connection.driver_connection.pgconn.ssl_in_use is not True
                        or connection.scalar(text("SELECT pg_catalog.current_database()")) != args.expected_database):
                    print("Restored database identity or client TLS verification failed.", file=sys.stderr)
                    return 1
                sessions, tokens = invalidate_restored_access(connection)
        finally:
            engine.dispose()
    except (SQLAlchemyError, RuntimeError, ValueError):
        print("Access recovery failed. Verify the target, TLS, schema, and recovery role. Keep ingress closed.", file=sys.stderr)
        return 1
    print(f"Recovery complete. Invalidated {sessions} browser sessions and {tokens} MCP tokens. Verified both tables are empty.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
