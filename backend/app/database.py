from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, NoSuchModuleError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from .config import DEMO_PROJECT_ID, DEMO_PROJECT_NAME, ROOT
from .models import Base, Project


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
    return engine


def initialize_database(engine, *, demo_space=None, bootstrap=True, require_revision=False):
    if demo_space is not None and bootstrap:
        Base.metadata.create_all(engine)
    else:
        tables = set(inspect(engine).get_table_names())
        if not Base.metadata.tables.keys() <= tables:
            raise RuntimeError("The MEMORA database schema must be initialized with 'alembic upgrade head' before startup.")
        if require_revision:
            scripts = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
            with engine.connect() as connection:
                revisions = set(connection.scalars(text("SELECT version_num FROM alembic_version"))) if "alembic_version" in tables else set()
            if revisions != set(scripts.get_heads()):
                raise RuntimeError("Apply the current MEMORA Alembic revision before starting the hosted service.")
    if demo_space is None:
        return

    with Session(engine) as db:
        if db.get(Project, DEMO_PROJECT_ID) is None:
            db.add(Project(id=DEMO_PROJECT_ID, name=DEMO_PROJECT_NAME, repository="", space=demo_space))
            db.commit()
