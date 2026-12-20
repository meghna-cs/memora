"""Worker-only staging approval and database identity checks."""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class ActivationRejected(RuntimeError):
    """Fixed operator-facing activation failure containing no configuration values."""


@dataclass(frozen=True)
class StagingApproval:
    job_id: str
    workspace_id: str
    project_id: str
    database_id: UUID
    host: str
    database: str
    role: str

    @classmethod
    def load(cls, env, job_id, url):
        try:
            approval = cls(
                str(UUID(env["MEMORA_STAGING_JOB_ID"])), str(UUID(env["MEMORA_STAGING_WORKSPACE_ID"])),
                str(UUID(env["MEMORA_STAGING_PROJECT_ID"])), UUID(env["MEMORA_STAGING_DATABASE_ID"]),
                env["MEMORA_STAGING_DATABASE_HOST"], env["MEMORA_STAGING_DATABASE_NAME"],
                env["MEMORA_STAGING_DATABASE_ROLE"],
            )
            target = make_url(url)
        except (KeyError, TypeError, ValueError, ArgumentError):
            raise ActivationRejected("A complete staging approval and PostgreSQL connection are required.") from None
        if approval.job_id != job_id:
            raise ActivationRejected("The selected job is not approved for staging.")
        if (target.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
                or not all((approval.host, approval.database, approval.role))
                or (target.host, target.database, target.username) != (approval.host, approval.database, approval.role)
                or any(char in approval.host for char in ",/ ")
                or target.query.get("sslmode") != "verify-full"
                or set(target.query) - {"sslmode", "sslrootcert", "channel_binding", "sslcert", "sslkey"}):
            raise ActivationRejected("The connection must match the approved staging PostgreSQL target and use verify-full.")
        return approval

    def verify_database(self, engine):
        with engine.connect() as connection:
            self.verify_connection(connection)

    def verify_connection(self, connection):
        identity = connection.execute(text("""
            SELECT current_database(), session_user, current_user,
                   pg_catalog.shobj_description(d.oid, 'pg_database') AS marker,
                   pg_catalog.pg_has_role(d.datdba, 'MEMBER') AS owns_database,
                   (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid = pg_backend_pid()) AS tls
            FROM pg_catalog.pg_database AS d WHERE d.datname = current_database()
        """)).one()
        if tuple(identity) != (self.database, self.role, self.role, f"memora:staging:{self.database_id}", False, True):
            raise ActivationRejected("The connected database is not the approved staging database.")
