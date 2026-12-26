import re
import sqlite3
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from backend.app import main
from backend.app.config import Settings
from backend.app.database import create_database_engine
from backend.app.models import Base
from test_hosted_service import HOSTED_DB, ORIGIN, TEST_SIGNUP_KEY, signup


class InsufficientPrivilege(sqlite3.ProgrammingError):
    sqlstate = "42501"


@pytest.mark.parametrize(("path", "route", "table", "tables"), [
    ("/api/auth/me", "me", "user_session", "app_user,user_session"),
    ("/api/workspaces", "list_workspaces", "workspace_membership", "workspace,workspace_membership"),
    ("/api/workspaces/{workspace}", "get_workspace", "workspace", "workspace,workspace_membership"),
    ("/api/workspaces/{workspace}/projects", "list_projects", "workspace_project", "workspace_project"),
    ("/api/workspaces/{workspace}/projects", "list_projects", "project_credential", "project_credential"),
    ("/api/workspaces/{workspace}/projects/{project}", "get_project", "project_credential", "project_credential"),
])
def test_hosted_read_permission_failure_has_safe_statement_diagnostics(tmp_path, monkeypatch, caplog,
                                                              path, route, table, tables):
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<html></html>", encoding="utf-8")
    engine = create_database_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(main, "initialize_database", lambda *args, **kwargs: None)
    settings = Settings(profile="service", frontend_origin=ORIGIN, database_url=HOSTED_DB,
                        web_dist=root, workspace_memory_store="render-env", signup_key=TEST_SIGNUP_KEY)

    def unexpected_provider_call(_request):
        pytest.fail("Workspace and project metadata reads must not call Geniffy.")

    email = "offline-user@example.com"
    private_data = f"{email} postgresql://offline-user:offline-password@invalid/db gnf_live_fixture"
    denied = set()

    @event.listens_for(engine, "do_execute")
    def deny_read(_cursor, statement, _parameters, _context):
        if statement.startswith("SELECT ") and any(
            re.search(rf"\b(?:FROM|JOIN) {relation}\b", statement) for relation in denied
        ):
            error = InsufficientPrivilege(private_data)
            error.diag = SimpleNamespace(message_primary=f"permission denied for table {table}")
            raise error

    with TestClient(main.create_app(settings, transport=httpx.MockTransport(unexpected_provider_call)),
                    base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        signup(client, email)
        workspace = client.post("/api/workspaces", json={"name": "Fixture workspace"}).json()["id"]
        project = client.post(f"/api/workspaces/{workspace}/projects", json={"name": "Fixture project"}).json()["id"]
        endpoint = path.format(workspace=workspace, project=project)

        denied.add(table)
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/ready").status_code == 200
        result = client.get(endpoint)
        assert result.status_code == 503
        assert result.json() == {"detail": "MEMORA database unavailable."}
        assert f"sqlstate=42501 route={route} operation=select tables={tables} denied_object=table:{table}" in caplog.text
        for value in (*private_data.split(), workspace, project):
            assert value not in caplog.text

        denied.remove(table)
        assert client.get(endpoint).status_code == 200
