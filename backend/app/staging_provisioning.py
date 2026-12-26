"""Worker-only staging approval and database identity checks."""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from .models import ProjectCredential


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
    account_binding: str

    def allows_job(self, job_id):
        return job_id == self.job_id

    def allows_project(self, _db, job, project):
        return (job.id, project.id, project.workspace_id, project.provider_account_binding) == (
            self.job_id, self.project_id, self.workspace_id, self.account_binding,
        )

    @classmethod
    def load(cls, env, job_id, url):
        try:
            approval = cls(
                str(UUID(env["MEMORA_STAGING_JOB_ID"])), str(UUID(env["MEMORA_STAGING_WORKSPACE_ID"])),
                str(UUID(env["MEMORA_STAGING_PROJECT_ID"])), UUID(env["MEMORA_STAGING_DATABASE_ID"]),
                env["MEMORA_STAGING_DATABASE_HOST"], env["MEMORA_STAGING_DATABASE_NAME"],
                env["MEMORA_STAGING_DATABASE_ROLE"],
                str(UUID(env["MEMORA_MANAGED_GENIFFY_BINDING"])),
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


@dataclass(frozen=True)
class AutomaticApproval:
    database_id: UUID
    host: str
    database: str
    role: str
    secret_backend: str
    account_binding: str

    @property
    def reference_prefix(self):
        return "pg-key/" if self.secret_backend == "postgres-encrypted" else "project-key/"

    @classmethod
    def load(cls, env, url):
        try:
            approval = cls(UUID(env["MEMORA_AUTO_DATABASE_ID"]), env["MEMORA_AUTO_DATABASE_HOST"],
                           env["MEMORA_AUTO_DATABASE_NAME"], env["MEMORA_AUTO_DATABASE_ROLE"],
                           env["MEMORA_SECRET_STORE"], str(UUID(env["MEMORA_MANAGED_GENIFFY_BINDING"])))
            target = make_url(url)
        except (KeyError, TypeError, ValueError, ArgumentError):
            raise ActivationRejected("Automatic provisioning requires a complete database identity.") from None
        if (env.get("MEMORA_AUTO_PROVISION") != "1" or approval.secret_backend not in {"vault", "postgres-encrypted"}
                or any(env.get(name) for name in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"))
                or target.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
                or not all((approval.host, approval.database, approval.role))
                or (target.host, target.database, target.username) != (approval.host, approval.database, approval.role)
                or any(char in approval.host for char in ",/ ")
                or target.query.get("sslmode") != "verify-full"
                or set(target.query) - {"sslmode", "sslrootcert", "channel_binding"}):
            raise ActivationRejected("Automatic provisioning requires its approved TLS-verified database and a managed store.")
        return approval

    def allows_job(self, job_id):
        return bool(job_id)

    def allows_project(self, db, _job, project):
        return project.provider_account_binding == self.account_binding and db.scalar(select(ProjectCredential.id).where(
            ProjectCredential.project_id == project.id, ProjectCredential.status == "active",
            ~ProjectCredential.secret_ref.startswith(self.reference_prefix),
        )) is None

    def verify_database(self, engine):
        with engine.connect() as connection:
            self.verify_connection(connection)

    def verify_connection(self, connection):
        tls = connection.connection.driver_connection.pgconn.ssl_in_use
        identity = connection.execute(text("""
            SELECT current_database(), session_user, current_user,
                   pg_catalog.shobj_description(d.oid, 'pg_database'),
                   pg_catalog.pg_has_role(d.datdba, 'MEMBER')
            FROM pg_catalog.pg_database AS d WHERE d.datname = current_database()
        """)).one()
        if tls is not True or tuple(identity) != (
            self.database, self.role, self.role, f"memora:auto:{self.database_id}", False,
        ):
            raise ActivationRejected("The connected database is not approved for automatic provisioning.")


@dataclass(frozen=True)
class LocalQueueApproval(AutomaticApproval):
    @classmethod
    def load(cls, env, url):
        try:
            approval = cls(UUID(env["MEMORA_STAGING_DATABASE_ID"]), env["MEMORA_STAGING_DATABASE_HOST"],
                           env["MEMORA_STAGING_DATABASE_NAME"], env["MEMORA_STAGING_DATABASE_ROLE"],
                           env["MEMORA_SECRET_STORE"], str(UUID(env["MEMORA_MANAGED_GENIFFY_BINDING"])))
            target = make_url(url)
        except (KeyError, TypeError, ValueError, ArgumentError):
            raise ActivationRejected("Local provisioning requires the complete disposable database identity.") from None
        if (env.get("MEMORA_LOCAL_AUTO_PROVISION") != "1" or approval.secret_backend != "postgres-encrypted"
                or any(env.get(name) for name in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"))
                or (approval.host, approval.database, approval.role) != (
                    "memora-smoke-pg", "memora_smoke", "memora_rollback_web")
                or (target.host, target.database, target.username) != (approval.host, approval.database, approval.role)
                or target.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
                or target.port not in {None, 5432} or target.password is not None
                or dict(target.query) != {"sslmode": "verify-full", "sslrootcert": "/worker-tls/ca.crt",
                                          "sslcert": "/worker-tls/client.crt", "sslkey": "/worker-tls/client.key"}):
            raise ActivationRejected("Local provisioning requires the certificate-authenticated disposable Docker database.")
        return approval

    def verify_connection(self, connection):
        StagingApproval("", "", "", self.database_id, self.host, self.database,
                        self.role, self.account_binding).verify_connection(connection)
        if connection.connection.driver_connection.pgconn.ssl_in_use is not True:
            raise ActivationRejected("The local worker requires verified client TLS.")
