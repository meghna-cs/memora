"""Integration against an explicitly isolated, empty loopback PostgreSQL test database."""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine, make_url

from backend.app.config import Settings
from backend.app.database import create_database_engine
from backend.app.main import create_app
from test_migrations import upgrade
from test_workspaces import BASE, ORIGIN, PASSWORD, create_workspace, login


def test_restricted_postgres_login_and_concurrent_project_admission():
    configured = os.getenv("MEMORA_TEST_POLICY_POSTGRES_URL")
    if not configured:
        pytest.skip("Set the disposable loopback MEMORA_TEST_POLICY_POSTGRES_URL to run this test.")
    url = make_url(configured)
    assert (url.drivername, url.host, url.database, url.username) == (
        "postgresql+psycopg", "127.0.0.1", "memora_policy_test", "memora_policy_owner",
    ) and url.port and url.port != 5432 and not url.query, "Refusing a non-fixture PostgreSQL target."
    owner = create_database_engine(configured)
    root = Path(__file__).resolve().parents[2]
    grant = "GRANT UPDATE (password_hash, updated_at) ON public.app_user TO memora_web;"
    fresh_grants = (root / "scripts/neon-runtime-roles.sql").read_text()
    operator_grant = (root / "scripts/neon-web-password-rehash.sql").read_text()
    assert grant in fresh_grants and grant in operator_grant
    try:
        with owner.connect() as db:
            assert db.execute(text("SELECT current_database(), current_user")).one() == (url.database, url.username)
            assert not inspect(db).get_table_names(schema="public"), "Refusing a nonempty fixture."
        upgrade(owner)
        with owner.begin() as db:
            db.exec_driver_sql("CREATE ROLE memora_web LOGIN PASSWORD 'disposable-policy-fixture'")
            db.exec_driver_sql("CREATE ROLE memora_worker NOLOGIN")
            for statement in re.findall(r"^GRANT\b[^;]+;", fresh_grants, flags=re.M):
                if statement != grant:
                    db.exec_driver_sql(statement)
            assert db.scalar(text("SELECT NOT has_column_privilege('memora_web','public.app_user','password_hash','UPDATE')"))
        runtime = url.set(username="memora_web", password="disposable-policy-fixture")
        settings = Settings(profile="service", database_url=runtime.render_as_string(hide_password=False),
                            max_projects_per_account=1, max_projects_total=1)
        app = create_app(settings)
        with TestClient(app, headers={"Origin": ORIGIN}, raise_server_exceptions=False) as client:
            user = login(client, "policy-owner")
            first = create_workspace(client, "First workspace")["id"]
            second = create_workspace(client, "Second workspace")["id"]
            legacy = PasswordHasher(time_cost=1, memory_cost=8192).hash(PASSWORD)
            with owner.begin() as db:
                db.execute(text("UPDATE app_user SET password_hash=:hash WHERE id=:id"), {"hash": legacy, "id": user})
                db.exec_driver_sql(grant)
                assert db.scalar(text("SELECT NOT has_column_privilege('memora_web','public.app_user','email','UPDATE')"))
                assert db.scalar(text("SELECT NOT has_table_privilege('memora_web','public.app_user','UPDATE')"))
                assert db.scalar(text("SELECT NOT has_column_privilege('memora_worker','public.app_user','password_hash','UPDATE')"))
            assert login(client, "policy-owner", register=False) == user
            with owner.connect() as db:
                stored = db.scalar(text("SELECT password_hash FROM app_user WHERE id=:id"), {"id": user})
            assert stored != legacy and not PasswordHasher().check_needs_rehash(stored)

            cookie = dict(client.cookies)
            first_count_read = Event()
            second_lock_requested = Event()
            release_first = Event()

            def before_execute(_conn, _cursor, statement, *_):
                if "pg_advisory_xact_lock" in statement and first_count_read.is_set():
                    second_lock_requested.set()

            def after_execute(_conn, _cursor, statement, *_):
                if "count(*)" in statement and "workspace_project.created_by" in statement and not first_count_read.is_set():
                    first_count_read.set()
                    assert release_first.wait(timeout=8)

            def create_project(workspace):
                peer = TestClient(app, cookies=cookie, headers={"Origin": ORIGIN}, raise_server_exceptions=False)
                return peer.post(f"{BASE}/{workspace}/projects", json={"name": "Concurrent project"})

            event.listen(Engine, "before_cursor_execute", before_execute)
            event.listen(Engine, "after_cursor_execute", after_execute)
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    try:
                        first_request = pool.submit(create_project, first)
                        assert first_count_read.wait(timeout=5)
                        second_request = pool.submit(create_project, second)
                        assert second_lock_requested.wait(timeout=5)
                        assert not second_request.done()
                    finally:
                        release_first.set()
                    results = [first_request.result(timeout=10), second_request.result(timeout=10)]
            finally:
                event.remove(Engine, "before_cursor_execute", before_execute)
                event.remove(Engine, "after_cursor_execute", after_execute)
            assert sorted(response.status_code for response in results) == [201, 409]
            assert "Your account" in next(r.json()["detail"] for r in results if r.status_code == 409)

            login(client, "second-policy-owner")
            another = create_workspace(client, "Independent account")["id"]
            denied = client.post(f"{BASE}/{another}/projects", json={"name": "Blocked by total limit"})
            assert denied.status_code == 409 and "total project limit" in denied.json()["detail"]
            paused_app = create_app(settings.model_copy(update={"project_creation_enabled": False}))
            with TestClient(paused_app, cookies=dict(client.cookies), headers={"Origin": ORIGIN}) as paused:
                denied = paused.post(f"{BASE}/{another}/projects", json={"name": "Blocked during handoff"})
                assert denied.status_code == 503 and "temporarily paused" in denied.json()["detail"]
            with owner.connect() as db:
                assert db.execute(text("SELECT (SELECT count(*) FROM workspace_project), "
                                       "(SELECT count(*) FROM provisioning_job)")).one() == (1, 1)
    finally:
        owner.dispose()
