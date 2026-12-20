import pytest
from pydantic import ValidationError
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from backend.app import config, database
from backend.app.config import Settings
from backend.app.models import Benchmark, Project


@pytest.mark.parametrize(("state", "message", "category"), [
    ("28P01", "private-driver-text", "authentication_failed"),
    (None, "password authentication failed for user private-driver-text", "authentication_failed"),
    (None, "SSL error: certificate verify failed: private-driver-text", "tls_certificate_verification_failed"),
    ("08006", "server certificate does not match host name private-driver-text", "tls_hostname_mismatch"),
    (None, "could not translate host name private-driver-text", "dns_resolution_failed"),
    ("ZZ999", "private-driver-text", "unclassified"),
])
def test_database_diagnostic_classifies_without_logging_driver_contents(state, message, category, caplog):
    class DriverError(Exception):
        sqlstate = state

    database.log_database_failure(OperationalError("private-sql", {"password": "private-parameter"},
                                                   DriverError(message)), phase="startup", stage="connect")
    assert f"category={category}" in caplog.text
    assert not any(value in caplog.text for value in ("private-driver-text", "private-sql", "private-parameter", "ZZ999"))


def test_default_demo_profile_and_environment_precedence(monkeypatch):
    monkeypatch.setattr(config, "dotenv_values", lambda _: {"GENIFFY_SPACE_ID": "file-space"})
    monkeypatch.setenv("MEMORA_LOAD_DOTENV", "1")
    monkeypatch.setenv("GENIFFY_SPACE_ID", "process-space")
    monkeypatch.setenv("MEMORA_PROFILE", "service")
    settings = Settings.load()
    assert settings.space == "process-space"
    assert settings.profile == "service"
    assert Settings().profile == "demo" and Settings().space == "team_nova"


def test_invalid_profile_and_origin_are_rejected_without_showing_input():
    with pytest.raises(ValidationError, match="profile"):
        Settings(profile="unknown")
    with pytest.raises(ValidationError, match="FRONTEND_ORIGIN") as error:
        Settings(frontend_origin="https://user:private-value@example.test")
    assert "private-value" not in str(error.value)


@pytest.mark.parametrize("url", ["unparseable-private-dsn", "mysql://user:private-value@localhost/ignored"])
def test_database_configuration_refuses_invalid_urls_without_echoing_them(url):
    with pytest.raises(ValueError, match="DATABASE_URL") as error:
        database.create_database_engine(url)
    assert url not in str(error.value)
    assert "private-value" not in str(error.value)


def test_postgresql_uses_psycopg_and_skips_sqlite_options(monkeypatch):
    monkeypatch.setattr(database, "create_engine", lambda url, **options: (url, options))
    listeners = []
    monkeypatch.setattr(database.event, "listen", lambda _, event, callback: listeners.append((event, callback)))
    url, options = database.create_database_engine("postgres://user:pass@localhost/memora")
    assert url.drivername == "postgresql+psycopg" and url.database == "memora"
    assert options["pool_pre_ping"] is True and options["hide_parameters"] is True
    assert options["connect_args"] == {"connect_timeout": 5}
    assert (options["pool_size"], options["max_overflow"], options["pool_timeout"]) == (3, 2, 5)
    assert listeners == [("handle_error", database.record_denied_statement)]
    ddl = str(CreateTable(Benchmark.__table__).compile(dialect=postgresql.dialect()))
    assert "uq_benchmark_project_id_trial_condition" in ddl
    assert "fk_benchmark_project_id_project" in ddl


def test_service_checks_schema_without_creating_tables_or_seeding(tmp_path):
    engine = database.create_database_engine(f"sqlite:///{(tmp_path / 'existing.db').as_posix()}")
    try:
        with pytest.raises(RuntimeError, match="schema must be initialized"):
            database.initialize_database(engine)
        assert inspect(engine).get_table_names() == []
        Project.metadata.create_all(engine)
        database.initialize_database(engine)
        with Session(engine) as db:
            assert db.get(Project, "memora") is None
    finally:
        engine.dispose()


def test_demo_initialization_keeps_existing_project_mapping():
    engine = database.create_database_engine("sqlite+pysqlite:///:memory:")
    try:
        assert isinstance(engine.pool, StaticPool)
        database.initialize_database(engine, demo_space="original-space")
        database.initialize_database(engine, demo_space="another-space")
        with Session(engine) as db:
            assert db.get(Project, "memora").space == "original-space"
    finally:
        engine.dispose()
