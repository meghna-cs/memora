import logging

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Table, create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, DBAPIError, NoSuchModuleError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.sql import Select, visitors

from .config import DEMO_PROJECT_ID, DEMO_PROJECT_NAME, ROOT
from .models import Base, Project


logger = logging.getLogger(__name__)
SQLSTATE_CATEGORIES = {
    "28P01": "authentication_failed",
    "28000": "authentication_failed",
    "42501": "insufficient_privilege",
    "3D000": "database_not_found",
    "3F000": "schema_not_found",
    "42P01": "table_not_found",
    "53300": "connection_limit",
    "57P03": "database_starting",
    "08001": "connection_failed",
    "08003": "connection_failed",
    "08006": "connection_failed",
}
# libpq connection failures often have no SQLSTATE. These fragments select a
# fixed category. Neither the matched text nor the original message is logged.
DRIVER_HINTS = {
    "tls_ca_unavailable": ("root certificate file", "could not load ssl root certificate",
                           "could not load system root certificates"),
    "tls_hostname_mismatch": ("does not match host name", "does not match hostname"),
    "tls_certificate_verification_failed": ("certificate verify failed", "certificate verification failed"),
    "tls_required": ("server does not support ssl", "ssl is required", "ssl connection is required"),
    "authentication_failed": ("password authentication failed", "no password supplied",
                              "authentication failed", "no pg_hba.conf entry",
                              "channel binding required", "role does not exist"),
    "dns_resolution_failed": ("could not translate host name", "name or service not known",
                             "temporary failure in name resolution"),
    "connection_timeout": ("timeout expired", "connection timed out", "connection timeout"),
    "connection_refused": ("connection refused",),
}
ERROR_TYPES = {
    "DatabaseError", "DataError", "InterfaceError", "InternalError", "IntegrityError",
    "NotSupportedError", "OperationalError", "ProgrammingError", "TimeoutError", "DBAPIError",
    "InvalidPassword", "InvalidAuthorizationSpecification", "InsufficientPrivilege",
    "InvalidCatalogName", "InvalidSchemaName", "UndefinedTable", "TooManyConnections",
    "CannotConnectNow", "ConnectionException", "ConnectionFailure", "SqlclientUnableToEstablishSqlconnection",
}


class DatabaseSchemaError(RuntimeError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def record_denied_statement(context):
    error = context.sqlalchemy_exception
    if not isinstance(error, DBAPIError) or getattr(error.orig, "sqlstate", None) != "42501":
        return
    compiled = getattr(context.execution_context, "compiled", None)
    statement = getattr(compiled, "statement", None)
    if isinstance(statement, Select):
        tables = {node.name for source in statement.get_final_froms() for node in visitors.iterate(source)
                  if isinstance(node, Table) and node.name in Base.metadata.tables}
        error.memora_select_tables = ",".join(sorted(tables))


def denied_database_object(driver):
    message = getattr(getattr(driver, "diag", None), "message_primary", None)
    for table in (*Base.metadata.tables, "alembic_version"):
        if message == f"permission denied for table {table}":
            return f"table:{table}"
    if message == "permission denied for schema public":
        return "schema:public"
    return "unknown"


def log_database_failure(error, *, phase, stage, route=None):
    driver = error.orig if isinstance(error, DBAPIError) else None
    state = getattr(driver, "sqlstate", None)
    if not isinstance(state, str) or state not in SQLSTATE_CATEGORIES:
        state = None
    error_type = type(error).__name__
    driver_type = type(driver).__name__
    category = SQLSTATE_CATEGORIES.get(state, "unclassified")
    if isinstance(error, DatabaseSchemaError):
        category = error.category if error.category in {"schema_missing", "revision_mismatch"} else "unclassified"
        error_type = "DatabaseSchemaError"
    elif driver is not None and (state is None or category == "connection_failed"):
        message = str(driver).casefold()
        category = next((kind for kind, hints in DRIVER_HINTS.items() if any(hint in message for hint in hints)),
                        category)
    elif error_type == "TimeoutError":
        category = "connection_pool_timeout"
    context = ""
    if phase == "request" and state == "42501":
        tables = getattr(error, "memora_select_tables", "")
        context = (f" route={route or 'unknown'} operation={'select' if tables else 'unknown'}"
                   f" tables={tables or 'unknown'} denied_object={denied_database_object(driver)}")
    logger.error(
        "event=database_failure phase=%s stage=%s category=%s exception_type=%s driver_exception_type=%s sqlstate=%s%s",
        phase, stage, category,
        error_type if error_type in ERROR_TYPES or error_type == "DatabaseSchemaError" else "other",
        driver_type if driver_type in ERROR_TYPES else "other" if driver is not None else "none",
        state or "none", context,
    )


def enable_sqlite_foreign_keys(connection, _record):
    # Python 3.12+ can open a transaction on connect. SQLite ignores this pragma inside one.
    autocommit = getattr(connection, "autocommit", None)
    if autocommit is not None:
        connection.autocommit = True
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA foreign_keys")
            if cursor.fetchone()[0] != 1:
                raise RuntimeError("SQLite foreign-key enforcement could not be enabled.")
        finally:
            cursor.close()
    finally:
        if autocommit is not None:
            connection.autocommit = autocommit


def create_database_engine(database_url):
    try:
        # Normalize the shorthand some PostgreSQL hosts return.
        url = make_url(database_url.replace("postgres://", "postgresql://", 1)
                       if database_url.startswith("postgres://") else database_url)
    except (ArgumentError, ValueError):
        raise ValueError("DATABASE_URL must be a valid SQLite or PostgreSQL SQLAlchemy URL.") from None

    backend = url.get_backend_name()
    options = {"hide_parameters": True}
    if backend == "sqlite":
        options["connect_args"] = {"check_same_thread": False}
        if url.database in (None, "", ":memory:") or url.query.get("mode") == "memory":
            options["poolclass"] = StaticPool
    elif backend == "postgresql":
        if url.drivername == "postgresql":
            url = url.set(drivername="postgresql+psycopg")
        options.update(pool_pre_ping=True, pool_size=3, max_overflow=2, pool_timeout=5,
                       connect_args={"connect_timeout": 5})
    else:
        raise ValueError("DATABASE_URL must select SQLite or PostgreSQL.")

    try:
        engine = create_engine(url, **options)
    except (ImportError, NoSuchModuleError, ArgumentError):
        raise ValueError("DATABASE_URL selects a missing or unsupported database driver.") from None
    if backend == "sqlite":
        event.listen(engine, "connect", enable_sqlite_foreign_keys)
    event.listen(engine, "handle_error", record_denied_statement)
    return engine


def initialize_database(engine, *, demo_space=None, bootstrap=True, require_revision=False):
    if demo_space is not None and bootstrap:
        Base.metadata.create_all(engine)
    else:
        stage = "connect"
        try:
            with engine.connect() as connection:
                stage = "schema_inspection"
                tables = set(inspect(connection).get_table_names())
                if "alembic_version" not in tables and not Base.metadata.tables.keys() <= tables:
                    raise DatabaseSchemaError(
                        "schema_missing", "The MEMORA database schema must be initialized with 'alembic upgrade head' before startup.",
                    )
                if require_revision:
                    stage = "revision_check"
                    scripts = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
                    revisions = set(connection.scalars(text("SELECT version_num FROM alembic_version"))) if "alembic_version" in tables else set()
                    if revisions != set(scripts.get_heads()):
                        raise DatabaseSchemaError(
                            "revision_mismatch", "Apply the current MEMORA Alembic revision before starting the hosted service.",
                        )
                stage = "schema_inspection"
                if not Base.metadata.tables.keys() <= tables:
                    raise DatabaseSchemaError(
                        "schema_missing", "The MEMORA database schema must be initialized with 'alembic upgrade head' before startup.",
                    )
        except (SQLAlchemyError, DatabaseSchemaError) as error:
            if require_revision:
                log_database_failure(error, phase="startup", stage=stage)
            raise
    if demo_space is None:
        return

    with Session(engine) as db:
        if db.get(Project, DEMO_PROJECT_ID) is None:
            db.add(Project(id=DEMO_PROJECT_ID, name=DEMO_PROJECT_NAME, repository="", space=demo_space))
            db.commit()
