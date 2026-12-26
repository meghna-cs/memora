from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import create_database_engine
from backend.app.models import (
    ProjectCredential, ProjectSecret, ProvisioningJob, Workspace, WorkspaceInvitation, WorkspaceMembership, WorkspaceProject,
    WorkspaceProjectGrant, utc_now,
)
from backend.app.project_provisioning import enqueue_provisioning

HEAD = "0012_account_agent_connections"

LEGACY_PROJECT = (
    "CREATE TABLE project (id VARCHAR(48) NOT NULL PRIMARY KEY, name VARCHAR NOT NULL, "
    "repository VARCHAR NOT NULL, space VARCHAR UNIQUE NOT NULL, created_at DATETIME NOT NULL)"
)
LEGACY_BENCHMARK = (
    "CREATE TABLE benchmark (id INTEGER PRIMARY KEY, project_id VARCHAR(48) NOT NULL REFERENCES project (id), "
    "trial VARCHAR NOT NULL, condition VARCHAR NOT NULL CHECK (condition IN ('off', 'on')), "
    "measurements JSON NOT NULL, created_at DATETIME NOT NULL, UNIQUE (project_id, trial, condition))"
)
LEGACY_RETRIEVAL = (
    "CREATE TABLE retrieval (id INTEGER PRIMARY KEY, project_id VARCHAR(48) NOT NULL REFERENCES project (id), "
    "mode VARCHAR NOT NULL, milliseconds INTEGER NOT NULL, succeeded BOOLEAN NOT NULL, created_at DATETIME NOT NULL)"
)


def revision_config(**options):
    return Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"), **options)


def upgrade(engine, revision="head"):
    with engine.connect() as connection:
        config = revision_config()
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


@pytest.fixture
def sqlite_engine(tmp_path):
    engine = create_database_engine(f"sqlite:///{(tmp_path / 'migration.db').as_posix()}")
    try:
        yield engine
    finally:
        engine.dispose()


def test_upgrade_preserves_unversioned_sqlite_demo(sqlite_engine):
    engine = sqlite_engine
    with engine.begin() as connection:
        connection.exec_driver_sql(LEGACY_PROJECT)
        connection.exec_driver_sql(LEGACY_BENCHMARK)
        connection.exec_driver_sql(LEGACY_RETRIEVAL)
        connection.exec_driver_sql("CREATE INDEX prototype_retrieval_index ON retrieval (project_id)")
        connection.exec_driver_sql("INSERT INTO project VALUES ('memora', 'Original demo', 'original-repo', 'team_nova', '2026-12-01')")
        connection.exec_driver_sql("INSERT INTO benchmark VALUES (7, 'memora', 'original-trial', 'on', '{}', '2026-12-01')")
        connection.exec_driver_sql("INSERT INTO retrieval VALUES (17, 'memora', 'briefing', 42, 1, '2026-12-01')")
        config = revision_config()
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        assert connection.scalar(text("SELECT name FROM project WHERE id = 'memora'")) == "Original demo"
        assert connection.scalar(text("SELECT trial FROM benchmark WHERE id = 7")) == "original-trial"
        assert connection.scalar(text("SELECT milliseconds FROM retrieval WHERE id = 17")) == 42
        assert {"app_user", "user_session", "workspace", "workspace_membership"} <= set(inspect(connection).get_table_names())
        assert connection.scalar(text("SELECT count(*) FROM workspace_project")) == 0


def test_fresh_sqlite_upgrade_and_repeat(sqlite_engine):
    upgrade(sqlite_engine)
    upgrade(sqlite_engine)
    with sqlite_engine.connect() as connection:
        assert {"project", "benchmark", "retrieval", "app_user", "user_session",
                "workspace_invitation"} <= set(inspect(connection).get_table_names())
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD


def test_upgrade_from_identity_preserves_users_sessions_and_demo_project(sqlite_engine):
    upgrade(sqlite_engine, "0002_identity")
    with sqlite_engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO app_user VALUES ('owner', 'owner@example.com', 'fixture', 'active', '2026-01-01', '2026-01-01')")
        connection.exec_driver_sql("INSERT INTO user_session VALUES ('session-fixture', 'owner', '2026-01-01', '2026-01-02')")
        connection.exec_driver_sql("INSERT INTO project VALUES ('memora', 'Existing demo', '', 'team_nova', '2026-01-01')")
    upgrade(sqlite_engine)
    with sqlite_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        assert connection.scalar(text("SELECT email FROM app_user WHERE id = 'owner'")) == "owner@example.com"
        assert connection.scalar(text("SELECT user_id FROM user_session WHERE token_hash = 'session-fixture'")) == "owner"
        assert connection.scalar(text("SELECT space FROM project WHERE id = 'memora'")) == "team_nova"
        assert connection.scalar(text("SELECT COUNT(*) FROM workspace")) == 0
        assert connection.scalar(text("SELECT COUNT(*) FROM workspace_membership")) == 0
        assert "workspace_id" not in {column["name"] for column in inspect(connection).get_columns("project")}


def seed_phase_3a(sqlite_engine):
    upgrade(sqlite_engine, "0003_workspaces")
    with sqlite_engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO app_user VALUES ('owner', 'owner@example.com', 'fixture', 'active', '2026-01-01', '2026-01-01')")
        connection.exec_driver_sql("INSERT INTO project VALUES ('memora', 'Existing demo', '', 'team_nova', '2026-01-01')")
    workspace_id = str(uuid4())
    with Session(sqlite_engine) as db:
        db.add(Workspace(id=workspace_id, name="Existing workspace", slug="existing-workspace", created_by="owner"))
        db.flush()
        db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace_id, role="owner", user_id="owner",
                                   owner_workspace_id=workspace_id))
        db.commit()
    return workspace_id


def test_upgrade_from_phase_3a_preserves_demo_and_memberships(sqlite_engine):
    workspace_id = seed_phase_3a(sqlite_engine)
    upgrade(sqlite_engine)
    upgrade(sqlite_engine)
    with Session(sqlite_engine) as db:
        assert db.get(Workspace, workspace_id).name == "Existing workspace"
        assert db.scalar(text("SELECT role FROM workspace_membership")) == "owner"
        assert db.scalar(text("SELECT space FROM project WHERE id = 'memora'")) == "team_nova"
        assert db.scalar(text("SELECT count(*) FROM workspace_project")) == 0
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == HEAD


def test_dashboard_upgrade_preserves_registered_project_and_seeds_only_its_creator(sqlite_engine):
    workspace_id = seed_phase_3a(sqlite_engine)
    upgrade(sqlite_engine, "0008_project_memory_access")
    project_id, credential_id = uuid4(), str(uuid4())
    space = f"memora-wp-{project_id.hex}"
    with Session(sqlite_engine) as db, db.begin():
        db.execute(WorkspaceProject.__table__.insert().values(id=str(project_id), workspace_id=workspace_id, name="Existing manual project",
                                slug="existing", created_by="owner", provider_space=space,
                                provider_status="pending_provisioning"))
        db.flush()
        db.add(ProjectCredential(id=credential_id, project_id=str(project_id), provider="geniffy", space=space,
                                 provider_key_id=5, secret_ref="render-key/fixture-only", version=1, status="active"))
        membership_id = db.scalar(select(WorkspaceMembership.id).where(WorkspaceMembership.user_id == "owner"))
    upgrade(sqlite_engine)
    upgrade(sqlite_engine)
    with Session(sqlite_engine) as db:
        assert db.get(ProjectCredential, credential_id).secret_ref == "render-key/fixture-only"
        assert db.get(WorkspaceProject, str(project_id)).provider_space == space
        assert db.get(WorkspaceProject, str(project_id)).provider_account_binding is None
        grant = db.scalars(select(WorkspaceProjectGrant)).one()
        assert (grant.project_id, grant.membership_id) == (str(project_id), membership_id)


def test_geniffy_binding_preserves_encrypted_keys_jobs_and_refuses_rebinding(sqlite_engine):
    workspace = seed_phase_3a(sqlite_engine)
    upgrade(sqlite_engine, "0009_workspace_dashboard")
    project, credential, job = uuid4(), str(uuid4()), str(uuid4())
    ref, space = f"pg-key/{credential}", f"memora-wp-{project.hex}"
    with Session(sqlite_engine) as db, db.begin():
        db.execute(WorkspaceProject.__table__.insert().values(
            id=str(project), workspace_id=workspace, name="Existing encrypted project", slug="encrypted",
            created_by="owner", provider_space=space, provider_status="pending_provisioning",
        ))
        db.add(ProjectSecret(reference=ref, ciphertext=b"opaque fixture"))
        db.add(ProjectCredential(id=credential, project_id=str(project), provider="geniffy", space=space,
                                 provider_key_id=17, secret_ref=ref, version=1, status="active"))
        db.add(ProvisioningJob(id=job, project_id=str(project), target_space=space, phase="retire",
                               status="verifying", attempt_number=1, revoked_key_id=16))
    upgrade(sqlite_engine)
    upgrade(sqlite_engine)
    with Session(sqlite_engine) as db:
        row = db.get(WorkspaceProject, str(project))
        assert row.provider_account_binding is None and row.provider_space == space
        assert db.get(ProjectSecret, ref).ciphertext == b"opaque fixture"
        assert db.get(ProjectCredential, credential).status == "active"
        assert db.get(ProvisioningJob, job).revoked_key_id == 16
        row.provider_account_binding = str(uuid4())
        with pytest.raises(IntegrityError, match="immutable"):
            db.commit()
        db.rollback()
        managed, binding = uuid4(), str(uuid4())
        row = WorkspaceProject(id=str(managed), workspace_id=workspace, name="Managed project", slug="managed",
                               created_by="owner", provider_space=f"memora-wp-{managed.hex}",
                               provider_status="pending_provisioning", provider_account_binding=binding)
        db.add(row)
        db.commit()
        row.provider_account_binding = None
        with pytest.raises(IntegrityError, match="immutable"):
            db.commit()


def test_upgrade_from_workspace_projects_preserves_projects_and_owner(sqlite_engine):
    workspace_id = seed_phase_3a(sqlite_engine)
    upgrade(sqlite_engine, "0004_workspace_projects")
    project_id = uuid4()
    with Session(sqlite_engine) as db:
        db.execute(WorkspaceProject.__table__.insert().values(id=str(project_id), workspace_id=workspace_id, name="Existing project", slug="existing",
                                created_by="owner", provider_space=f"memora-wp-{project_id.hex}",
                                provider_status="pending_provisioning"))
        db.commit()
    upgrade(sqlite_engine)
    upgrade(sqlite_engine)
    with Session(sqlite_engine) as db:
        assert db.get(WorkspaceProject, str(project_id)).name == "Existing project"
        assert db.scalar(text("SELECT role FROM workspace_membership")) == "owner"
        assert db.scalar(text("SELECT space FROM project WHERE id = 'memora'")) == "team_nova"
        assert db.scalar(text("SELECT count(*) FROM workspace_invitation")) == 0
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []


def test_upgrade_from_invitations_preserves_rows_and_enforces_project_space_mapping(sqlite_engine):
    workspace_id = seed_phase_3a(sqlite_engine)
    upgrade(sqlite_engine, "0005_workspace_invitations")
    invitation_id, project_id = uuid4(), uuid4()
    space = f"memora-wp-{project_id.hex}"
    with Session(sqlite_engine) as db:
        db.execute(WorkspaceProject.__table__.insert().values(id=str(project_id), workspace_id=workspace_id, name="Existing project", slug="existing",
                                created_by="owner", provider_space=space, provider_status="pending_provisioning"))
        db.add(WorkspaceInvitation(id=str(invitation_id), workspace_id=workspace_id, invited_email="member@example.com",
                                   token_digest="0" * 64, invited_role="member", invited_by="owner", expires_at=utc_now()))
        db.commit()
    upgrade(sqlite_engine)
    upgrade(sqlite_engine)
    with Session(sqlite_engine) as db:
        assert db.get(WorkspaceInvitation, str(invitation_id)).invited_email == "member@example.com"
        assert db.get(WorkspaceProject, str(project_id)).provider_space == space
        job = enqueue_provisioning(db, str(project_id))
        assert job.target_space == space
        job.target_space = f"memora-wp-{uuid4().hex}"
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            db.commit()
        db.rollback()
        assert not db.scalars(select(ProvisioningJob)).all()


def test_failed_project_migration_rolls_back_and_retries(sqlite_engine):
    workspace_id = seed_phase_3a(sqlite_engine)

    def interrupt(connection, _cursor, statement, *_args):
        if statement.strip().startswith("CREATE INDEX ix_workspace_project_workspace_archived"):
            assert inspect(connection).has_table("workspace_project")
            raise RuntimeError("simulated interruption during workspace project migration")

    event.listen(sqlite_engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="simulated interruption during workspace project migration"):
            upgrade(sqlite_engine)
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", interrupt)
    with Session(sqlite_engine) as db:
        assert not inspect(db.connection()).has_table("workspace_project")
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0003_workspaces"
        assert db.get(Workspace, workspace_id).name == "Existing workspace"
        assert db.scalar(text("SELECT space FROM project WHERE id = 'memora'")) == "team_nova"
    upgrade(sqlite_engine)
    assert inspect(sqlite_engine).has_table("workspace_project")


@pytest.mark.parametrize(("statements", "error"), [
    ([LEGACY_PROJECT.replace("space VARCHAR UNIQUE", "space VARCHAR")], r"missing UNIQUE \(space\)"),
    ([LEGACY_PROJECT.replace("repository VARCHAR NOT NULL, ", "")], "missing column repository"),
    ([LEGACY_PROJECT.replace("space VARCHAR UNIQUE", "space INTEGER UNIQUE")], "space has incompatible type"),
    ([LEGACY_PROJECT, LEGACY_BENCHMARK.replace(" REFERENCES project (id)", "")], "foreign key"),
    ([LEGACY_PROJECT, LEGACY_BENCHMARK.replace(", UNIQUE (project_id, trial, condition)", "")], "missing UNIQUE"),
    ([LEGACY_PROJECT, LEGACY_BENCHMARK.replace("'off', 'on'", "'OFF', 'ON'")], "missing CHECK"),
    ([LEGACY_PROJECT, LEGACY_RETRIEVAL], "missing non-partial index"),
    ([LEGACY_PROJECT, LEGACY_RETRIEVAL, "CREATE INDEX legacy ON retrieval (project_id) WHERE succeeded = 1"],
     "missing non-partial index"),
])
def test_rejects_incompatible_legacy_schema(sqlite_engine, statements, error):
    with sqlite_engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
    old_tables = inspect(sqlite_engine).get_table_names()
    with pytest.raises(RuntimeError, match=error):
        upgrade(sqlite_engine)
    assert inspect(sqlite_engine).get_table_names() == old_tables


def test_rejects_legacy_foreign_key_violations(sqlite_engine):
    # A legacy connection can have foreign-key enforcement disabled.
    legacy_engine = create_engine(sqlite_engine.url)
    try:
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql(LEGACY_PROJECT)
            connection.exec_driver_sql(LEGACY_BENCHMARK)
            connection.exec_driver_sql("INSERT INTO benchmark VALUES (7, 'orphan', 'trial', 'on', '{}', '2026-12-01')")
    finally:
        legacy_engine.dispose()
    with pytest.raises(RuntimeError, match="existing rows violate foreign keys"):
        upgrade(sqlite_engine)
    with sqlite_engine.connect() as connection:
        assert connection.scalar(text("SELECT project_id FROM benchmark WHERE id = 7")) == "orphan"
        assert "app_user" not in inspect(connection).get_table_names()


def test_revalidates_baseline_stamped_by_an_older_installer(sqlite_engine):
    with sqlite_engine.begin() as connection:
        connection.exec_driver_sql(LEGACY_PROJECT.replace("space VARCHAR UNIQUE", "space VARCHAR"))
        connection.exec_driver_sql(LEGACY_BENCHMARK)
        connection.exec_driver_sql(LEGACY_RETRIEVAL)
        connection.exec_driver_sql("CREATE INDEX legacy_retrieval ON retrieval (project_id)")
        config = revision_config()
        config.attributes["connection"] = connection
        command.stamp(config, "0001_demo_baseline")
    with pytest.raises(RuntimeError, match=r"missing UNIQUE \(space\)"):
        upgrade(sqlite_engine)
    with sqlite_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0001_demo_baseline"
        assert not inspect(connection).has_table("app_user")


@pytest.mark.parametrize("existing", [("app_user",), ("user_session",), ("app_user", "user_session")])
def test_pending_identity_revision_preserves_preexisting_tables(sqlite_engine, existing):
    upgrade(sqlite_engine, "0001_demo_baseline")
    with sqlite_engine.begin() as connection:
        for table in existing:
            connection.exec_driver_sql(f"CREATE TABLE {table} (sentinel VARCHAR)")
            connection.exec_driver_sql(f"INSERT INTO {table} VALUES ('preserve this record')")
    for _ in range(2):
        with pytest.raises(RuntimeError, match="0002_identity is pending but identity tables already exist"):
            upgrade(sqlite_engine)
    with sqlite_engine.connect() as connection:
        assert set(inspect(connection).get_table_names()) & {"app_user", "user_session"} == set(existing)
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0001_demo_baseline"
        for table in existing:
            assert connection.scalar(text(f"SELECT sentinel FROM {table}")) == "preserve this record"


@pytest.mark.parametrize("outer_transaction", [False, True])
def test_interrupted_identity_migration_rolls_back_and_can_be_retried(sqlite_engine, outer_transaction):
    upgrade(sqlite_engine, "0001_demo_baseline")

    def interrupt(connection, _cursor, statement, *_args):
        if statement.strip().startswith("CREATE TABLE user_session"):
            assert inspect(connection).has_table("app_user")
            raise RuntimeError("simulated interruption after app_user DDL")

    event.listen(sqlite_engine, "before_cursor_execute", interrupt)
    try:
        if outer_transaction:
            with sqlite_engine.begin() as connection:
                assert not connection.connection.driver_connection.in_transaction
                config = revision_config()
                config.attributes["connection"] = connection
                with pytest.raises(RuntimeError, match="simulated interruption"):
                    command.upgrade(config, "head")
                assert not inspect(connection).has_table("app_user")
        else:
            with pytest.raises(RuntimeError, match="simulated interruption"):
                upgrade(sqlite_engine)
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", interrupt)
    with sqlite_engine.connect() as connection:
        assert not {"app_user", "user_session"} & set(inspect(connection).get_table_names())
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0001_demo_baseline"
    upgrade(sqlite_engine)
    assert {"app_user", "user_session"} <= set(inspect(sqlite_engine).get_table_names())


def test_sqlite_session_foreign_key_and_user_delete_cascade(sqlite_engine):
    upgrade(sqlite_engine)
    sqlite_engine.dispose()
    with sqlite_engine.connect() as connection, sqlite_engine.begin() as writer:
        assert all(db.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1 for db in (connection, writer))
        with pytest.raises(IntegrityError, match="FOREIGN KEY"), writer.begin_nested():
            writer.exec_driver_sql("INSERT INTO user_session VALUES ('orphan', 'unknown', '2026-01-01', '2026-01-02')")
        writer.exec_driver_sql("INSERT INTO app_user VALUES ('owner', 'owner@example.com', 'fixture', 'active', '2026-01-01', '2026-01-01')")
        writer.exec_driver_sql("INSERT INTO user_session VALUES ('valid', 'owner', '2026-01-01', '2026-01-02')")
        assert writer.scalar(text("SELECT COUNT(*) FROM user_session")) == 1
        writer.exec_driver_sql("DELETE FROM app_user WHERE id = 'owner'")
        assert writer.scalar(text("SELECT COUNT(*) FROM user_session")) == 0


def test_fresh_postgresql_offline_migrations():
    output = StringIO()
    config = revision_config(output_buffer=output)
    config.set_main_option("sqlalchemy.url", "postgresql://localhost/memora")
    command.upgrade(config, "head", sql=True)
    ddl = output.getvalue()
    assert "CREATE TABLE app_user" in ddl and "TIMESTAMP WITH TIME ZONE" in ddl
    assert "uq_app_user_email" in ddl and "ix_user_session_expires_at" in ddl
    assert "CREATE TABLE workspace_membership" in ddl
    assert "ALTER TABLE workspace ADD CONSTRAINT fk_workspace_id_workspace_membership" in ddl
    assert "DEFERRABLE INITIALLY DEFERRED" in ddl
    assert "CREATE TABLE workspace_project" in ddl
    assert "uq_workspace_project_provider_space" in ddl and "fk_workspace_project_workspace_id_workspace" in ddl
    assert "CREATE TABLE workspace_invitation" in ddl
    assert "uq_workspace_invitation_token_digest" in ddl
    assert "CREATE UNIQUE INDEX uq_workspace_invitation_pending_email" in ddl
    assert "WHERE status = 'pending'" in ddl
    assert "CREATE TABLE provisioning_job" in ddl and "CREATE TABLE project_credential" in ddl
    assert "CREATE UNIQUE INDEX uq_provisioning_job_active_project" in ddl
    assert "CREATE TABLE project_mcp_token" in ddl and "CREATE TABLE project_secret" in ddl
    assert "CREATE TABLE workspace_project_grant" in ddl and "CREATE TABLE workspace_retrieval" in ddl
    assert "CREATE TABLE workspace_benchmark" in ddl
    assert "FOREIGN KEY(project_id, target_space) REFERENCES workspace_project" in ddl
