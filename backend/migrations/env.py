from alembic import context
from sqlalchemy.engine import make_url

from backend.app.config import Settings
from backend.app.database import create_database_engine
from backend.app.models import Base


def run_migrations(connection, **options):
    context.configure(connection=connection, target_metadata=Base.metadata, **options)
    with context.begin_transaction():
        context.run_migrations()


def migrate(connection):
    if connection.dialect.name != "sqlite":
        run_migrations(connection)
        return

    # A SQLAlchemy transaction alone does not start a real transaction before SQLite DDL.
    # Keep the schema changes and Alembic revision update in the same database transaction.
    driver = connection.connection.driver_connection
    if connection.in_transaction():
        if not driver.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        with connection.begin_nested():
            run_migrations(connection, transactional_ddl=True)
    else:
        with connection.begin():
            if not driver.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            run_migrations(connection, transactional_ddl=True)


if context.is_offline_mode():
    configured = context.config.get_main_option("sqlalchemy.url") or Settings.load().database_url
    if configured.startswith("postgres://"):
        configured = "postgresql://" + configured.removeprefix("postgres://")
    dialect = make_url(configured).get_backend_name()
    context.configure(dialect_name=dialect, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif (connection := context.config.attributes.get("connection")) is not None:
    migrate(connection)
else:
    engine = create_database_engine(context.config.get_main_option("sqlalchemy.url") or Settings.load().database_url)
    try:
        with engine.connect() as connection:
            migrate(connection)
    finally:
        engine.dispose()
