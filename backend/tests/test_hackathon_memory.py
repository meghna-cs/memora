import json
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.orm import Session

from backend.app import config
from backend.app.config import Settings
from backend.app.database import create_database_engine
from backend.app.main import create_app
from backend.app.models import ProvisioningJob, WorkspaceMembership, WorkspaceProject, WorkspaceProjectGrant, utc_now
from test_workspaces import create_workspace, login


def test_hackathon_configuration_refuses_other_databases_and_dotenv(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("MEMORA_HACKATHON_DEMO", "1")
    monkeypatch.setenv("MEMORA_PROFILE", "service")
    monkeypatch.delenv("MEMORA_HACKATHON_PROJECT_KEYS_JSON", raising=False)
    monkeypatch.setattr(config, "dotenv_values", lambda *_: pytest.fail("Unexpected dotenv read"))
    monkeypatch.setenv("MEMORA_LOAD_DOTENV", "1")
    with pytest.raises(ValueError, match="MEMORA_LOAD_DOTENV=0"):
        Settings.load()
    monkeypatch.setenv("MEMORA_LOAD_DOTENV", "0")
    for url in ("postgresql://example.invalid/unreachable", "sqlite:///:memory:",
                f"sqlite:///{(tmp_path / 'existing.sqlite3').as_posix()}"):
        monkeypatch.setenv("DATABASE_URL", url)
        with pytest.raises(ValueError, match="dedicated hackathon SQLite"):
            Settings.load()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{config.hackathon_database_path().as_posix()}")
    assert Settings.load().hackathon_demo
    malformed = "SYNTHETIC_INPUT_MUST_NOT_APPEAR"
    monkeypatch.setenv("MEMORA_HACKATHON_PROJECT_KEYS_JSON", malformed)
    with pytest.raises(ValueError) as failure:
        Settings.load()
    assert malformed not in str(failure.value)


class OfflineMemory:
    def __init__(self, *projects):
        self.names = {project: f"memora-wp-{project.hex}" for project in projects}
        self.keys = {project: SecretStr(f"gnf_live_fixture_{index}") for index, project in enumerate(self.names)}
        self.bound = {f"Bearer {self.keys[project].get_secret_value()}": space for project, space in self.names.items()}
        self.records = {space: {} for space in self.names.values()}
        self.calls = []
        self.limited = True
        self.before_request = None

    def __call__(self, request):
        space, path = request.headers["X-Geniffy-Space"], request.url.path
        assert request.url.host == "api.geniffy.com"
        assert space in self.records
        self.calls.append((request.method, space, path))
        if self.before_request:
            self.before_request(path)
        bound = self.bound[request.headers["Authorization"]]
        if path == "/v1/me":
            return httpx.Response(200, json={"limited": self.limited})
        if bound != space:
            return httpx.Response(403, json={"error": {"code": "out_of_scope"}})
        stored = self.records[space]
        if path == "/v1/sources":
            rows = list(stored.values())
            external_id = request.url.params.get("external_id")
            if external_id:
                rows = [row for row in rows if row["external_id"] == external_id]
            return httpx.Response(200, json={"sources": rows, "total": len(rows), "next": None})
        if path == "/v1/search":
            cue = json.loads(request.content)["q"].casefold()
            return httpx.Response(200, json={"memories": [
                {"text": row["text"], "source": {"id": row["id"]}}
                for row in stored.values() if cue in row["text"].casefold()
            ]})
        if path == "/v1/memories" and request.method == "POST":
            data = json.loads(request.content)
            previous = stored.get(data["external_id"])
            identifier = previous["id"] if previous else f"source-{len(stored) + 1}"
            row = stored[data["external_id"]] = {**data, "id": identifier, "status": "reading"}
            return httpx.Response(201, json={"source": {"id": row["id"], "status": row["status"]}})
        pytest.fail(f"Unexpected offline provider path: {path}")


@pytest.fixture
def hackathon(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = config.hackathon_database_path()
    path.parent.mkdir()
    settings = Settings(profile="service", hackathon_demo=True, database_url=f"sqlite:///{path.as_posix()}")
    engine = create_database_engine(settings.database_url)
    migration = Config("alembic.ini")
    with engine.begin() as connection:
        migration.attributes["connection"] = connection
        command.upgrade(migration, "head")
    ids = (uuid4(), uuid4(), uuid4())
    offline = OfflineMemory(*ids[:2])
    settings = Settings(profile="service", hackathon_demo=True, database_url=settings.database_url,
                        hackathon_project_keys=offline.keys)
    app = create_app(settings, transport=httpx.MockTransport(offline))
    try:
        with TestClient(app, headers={"Origin": settings.frontend_origin}, client=("127.0.0.1", 55555)) as client:
            login(client, "hackathon-owner")
            workspace = create_workspace(client, "Hackathon")
            other = create_workspace(client, "Another workspace")
            paths = []
            for counter, (identifier, parent) in enumerate(zip(ids, (workspace, other, workspace))):
                monkeypatch.setattr("backend.app.workspace_projects.uuid4", lambda: identifier)
                base = f"/api/workspaces/{parent['id']}/projects"
                response = client.post(base, json={"name": f"Project {counter}"})
                assert response.status_code == 201
                paths.append(f"{base}/{identifier}")
            assert offline.calls == []
            yield client, engine, workspace["id"], paths, offline
    finally:
        engine.dispose()


NOTE = {"type": "PROJECT_CONTEXT", "title": "Artifact retention", "summary": "Keep the violet manifest.",
        "source_agent": "MEMORA"}


def test_save_to_recall_and_project_isolation(hackathon):
    client, _, workspace, (first, second, unmapped), offline = hackathon
    assert client.get(first).json()["memory_configured"] is True
    assert "memory_configured" not in client.get(unmapped).json()
    count = len(offline.calls)
    assert client.get(f"{unmapped}/memories").status_code == 409
    assert client.get(f"/api/workspaces/{workspace}/projects/{second.rsplit('/', 1)[1]}/memories").status_code == 404
    assert len(offline.calls) == count

    response = client.post(f"{first}/memories", json=NOTE)
    assert response.status_code == 201
    assert response.json()["learning_status"] == "reading"
    assert client.get(f"{first}/memories").json()["items"][0]["title"] == NOTE["title"]
    count = len(offline.calls)
    assert client.get(f"{first}/memories").status_code == 200
    assert len(offline.calls) == count
    recalled = client.post(f"{first}/search", json={"cue": "violet manifest"})
    assert NOTE["summary"] in recalled.json()["memories"][0]["text"]
    assert client.post(f"{second}/search", json={"cue": "violet manifest"}).json() == {"memories": []}
    assert client.get(f"{second}/memories").json()["items"] == []


def assert_denied(client, path, status):
    assert client.get(f"{path}/memories").status_code == status
    assert client.post(f"{path}/memories", json=NOTE).status_code == status
    assert client.post(f"{path}/search", json={"cue": "anything"}).status_code == status


def test_denied_after_warm_cache_removal_and_archival(hackathon):
    client, engine, workspace, (first, *_), offline = hackathon
    client.cookies.clear()
    assert_denied(client, first, 401)
    assert not offline.calls
    member = login(client, "hackathon-member")
    assert_denied(client, first, 404)
    assert not offline.calls
    with Session(engine) as db:
        membership = WorkspaceMembership(id=str(uuid4()), workspace_id=workspace, user_id=member, role="member")
        db.add(membership)
        db.flush()
        db.add(WorkspaceProjectGrant(project_id=first.rsplit("/", 1)[1], membership_id=membership.id))
        db.commit()
    assert client.get(f"{first}/memories").status_code == 200
    count = len(offline.calls)
    login(client, "hackathon-owner", register=False)
    assert client.delete(f"/api/workspaces/{workspace}/members/{member}").status_code == 204
    login(client, "hackathon-member", register=False)
    assert_denied(client, first, 404)
    assert len(offline.calls) == count
    login(client, "hackathon-owner", register=False)
    response = client.post(f"{first}/archive")
    assert response.status_code == 200 and "memory_configured" not in response.json()
    assert_denied(client, first, 404)
    assert len(offline.calls) == count


@pytest.mark.parametrize("fault", ["account-level", "other-space"])
def test_wrong_provider_key_cannot_reach_memory(hackathon, fault):
    client, _, _, (first, *_), offline = hackathon
    if fault == "account-level":
        offline.limited = False
    else:
        bearer = next(iter(offline.bound))
        offline.bound[bearer] = list(offline.names.values())[1]
    assert client.post(f"{first}/memories", json=NOTE).status_code == 403
    assert [call[2] for call in offline.calls] == (["/v1/me"] if fault == "account-level"
                                                    else ["/v1/me", "/v1/sources"])


def test_provider_overrides_rejected_without_provider_calls(hackathon):
    client, _, _, (first, *_), offline = hackathon
    assert client.get(f"{first}/memories?space=other").status_code == 422
    assert client.get(f"{first}/memories", headers={"X-Geniffy-Space": "other"}).status_code == 422
    assert client.post(f"{first}/memories", json={**NOTE, "provider_url": "https://example.invalid"}).status_code == 422
    assert client.post(f"{first}/search", json={"cue": "anything", "key": "unknown"}).status_code == 422
    assert not offline.calls


def test_wrong_stored_reservation_never_reaches_provider(hackathon):
    client, engine, _, (first, *_), offline = hackathon
    identifier = first.rsplit('/', 1)[1]
    with Session(engine) as db:
        db.execute(delete(ProvisioningJob).where(ProvisioningJob.project_id == identifier))
        db.get(WorkspaceProject, identifier).provider_space = f"memora-wp-{uuid4().hex}"
        db.commit()
    assert_denied(client, first, 409)
    assert not offline.calls


def test_rechecks_archival_between_provider_calls(hackathon):
    client, engine, _, (first, *_), offline = hackathon

    def archive_on_identity(path):
        if path == "/v1/me":
            with Session(engine) as db:
                db.get(WorkspaceProject, first.rsplit('/', 1)[1]).archived_at = utc_now()
                db.commit()

    offline.before_request = archive_on_identity
    assert client.post(f"{first}/memories", json=NOTE).status_code == 404
    assert [call[2] for call in offline.calls] == ["/v1/me"]
