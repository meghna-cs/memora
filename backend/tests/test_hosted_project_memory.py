from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
from pydantic import SecretStr, ValidationError
import pytest
from sqlalchemy.orm import Session

from backend.app import main
from backend.app.config import Settings
from backend.app.models import ProjectCredential, ProvisioningJob, WorkspaceMembership, utc_now
from backend.app.provider_secrets import RenderProjectSecrets
from backend.register_project_memory import register, RegistrationRejected
from test_hackathon_memory import NOTE, OfflineMemory
from test_hosted_service import HOSTED_DB, ORIGIN, hosted_api, signup


@pytest.fixture
def pilot(hosted_api, monkeypatch):
    config, engine = hosted_api
    config = Settings(profile="service", frontend_origin=ORIGIN, database_url=HOSTED_DB,
                      web_dist=config.web_dist, workspace_memory_store="render-env")
    provider = None

    def send(request):
        assert provider is not None
        return provider(request)

    transport = httpx.MockTransport(send)
    with TestClient(main.create_app(config, transport=transport), base_url=ORIGIN,
                    headers={"Origin": ORIGIN}, client=("203.0.113.9", 50000)) as client:
        signup(client, "pilot-owner@example.com")
        spaces = [UUID(client.post("/api/workspaces", json={"name": label}).json()["id"])
                  for label in ("First workspace", "Second workspace")]
        paths, projects = [], []
        for workspace in (*spaces, spaces[0]):
            prefix = f"/api/workspaces/{workspace}/projects"
            response = client.post(prefix, json={"name": f"Project {len(projects) + 1}"})
            assert response.status_code == 201
            project = UUID(response.json()["id"])
            projects.append(project)
            paths.append(f"{prefix}/{project}")
        provider = OfflineMemory(*projects[:2])

        def enable(index, *, use_key=None):
            credential = uuid4()
            target = projects[index]
            secret = provider.keys[target] if use_key is None else use_key
            register(engine, workspace_id=spaces[index], project_id=target, credential_id=credential,
                     key_id=41 + index, cutoff=utc_now() + timedelta(days=1), secret=secret, transport=transport)
            monkeypatch.setenv(RenderProjectSecrets.variable(credential), secret.get_secret_value())
            return credential

        yield client, engine, spaces, projects, paths, provider, enable


def test_render_store_requires_hosted_configuration():
    with pytest.raises(ValidationError, match="hosted service"):
        Settings(profile="service", workspace_memory_store="render-env")


def test_hosted_routes_require_registration_and_support_reads_and_writes(pilot):
    client, engine, spaces, projects, (first, second, other), provider, enable = pilot
    assert client.get(f"{first}/memories").status_code == 409
    assert client.get(first).json()["provider_status"] == "pending_provisioning"
    assert not provider.calls
    credential = enable(0)
    enable(1)
    with Session(engine) as db:
        stored = db.get(ProjectCredential, str(credential))
        assert stored.status == "active" and stored.confirmed_expiry is None
        assert provider.keys[projects[0]].get_secret_value() not in stored.secret_ref
        job = db.query(ProvisioningJob).filter_by(project_id=str(projects[0])).one()
        assert job.status == "ready"
    assert client.get(first).json()["provider_status"] == "ready"
    assert {item["provider_status"] for item in client.get(f"/api/workspaces/{spaces[0]}/projects").json()} == {"ready", "pending_provisioning"}
    assert client.post(f"{first}/memories", json=NOTE).status_code == 201
    assert client.get(f"{first}/memories").json()["items"][0]["title"] == NOTE["title"]
    assert NOTE["summary"] in client.post(f"{first}/search", json={"cue": "violet manifest"}).json()["memories"][0]["text"]
    assert client.post(f"{second}/search", json={"cue": "violet manifest"}).json() == {"memories": []}
    assert client.get(f"{other}/memories").status_code == 409


def test_hosted_member_revocation_workspace_mismatch_and_cache(pilot, monkeypatch):
    client, engine, spaces, projects, (first, *_), provider, enable = pilot
    enable(0)
    assert client.get(f"{first}/memories").status_code == 200
    count = len(provider.calls)
    signup(client, "outsider@example.com")
    member = client.get("/api/auth/me").json()["id"]
    with Session(engine) as db:
        db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=str(spaces[0]), user_id=member, role="member"))
        db.commit()
    assert client.get(f"{first}/memories").status_code == 200
    assert len(provider.calls) == count
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter_by(workspace_id=str(spaces[0]), user_id=member).delete()
        db.commit()

    def unexpected(*_args):
        pytest.fail("Denied requests must not resolve secrets.")

    monkeypatch.setattr(RenderProjectSecrets, "get", unexpected)
    assert client.get(f"{first}/memories").status_code == 404
    assert client.post(f"{first}/memories", json=NOTE).status_code == 404
    assert client.post(f"{first}/search", json={"cue": "violet manifest"}).status_code == 404
    assert client.get(f"/api/workspaces/{spaces[1]}/projects/{projects[0]}/memories").status_code == 404
    client.cookies.clear()
    assert client.get(f"{first}/memories").status_code == 401
    assert len(provider.calls) == count


@pytest.mark.parametrize(("problem", "status"), [("expired", 409), ("missing", 503), ("changed", 503)])
def test_hosted_fails_closed_when_active_credential_is_unusable(pilot, monkeypatch, problem, status):
    client, engine, _, projects, (first, *_), provider, enable = pilot
    identifier = enable(0)
    assert client.get(f"{first}/memories").status_code == 200
    count = len(provider.calls)
    if problem == "expired":
        with Session(engine) as db:
            db.get(ProjectCredential, str(identifier)).requested_expiry = utc_now() - timedelta(seconds=1)
            db.commit()
    elif problem == "missing":
        monkeypatch.delenv(RenderProjectSecrets.variable(identifier))
    else:
        monkeypatch.setenv(RenderProjectSecrets.variable(identifier), provider.keys[projects[1]].get_secret_value())
    assert client.post(f"{first}/search", json={"cue": "anything"}).status_code == status
    assert client.get(first).json()["provider_status"] == "pending_provisioning"
    assert len(provider.calls) == count


def test_operator_refuses_wrong_space_and_leaves_no_activation(pilot):
    client, engine, _, projects, (first, *_), provider, enable = pilot
    with pytest.raises(HTTPException) as error:
        enable(0, use_key=provider.keys[projects[1]])
    assert error.value.status_code == 403
    assert [call[2] for call in provider.calls] == ["/v1/me", "/v1/sources"]
    with Session(engine) as db:
        assert db.query(ProjectCredential).count() == 0
        assert db.query(ProvisioningJob).filter_by(project_id=str(projects[0])).one().status == "queued"
    assert client.get(first).json()["provider_status"] == "pending_provisioning"


def test_operator_refuses_expired_cutoff_without_provider_access(pilot):
    _, engine, spaces, projects, _, provider, _ = pilot
    with pytest.raises(RegistrationRejected, match="30 days"):
        register(engine, workspace_id=spaces[0], project_id=projects[0], credential_id=uuid4(), key_id=1,
                 cutoff=utc_now() - timedelta(seconds=1), secret=SecretStr("gnf_live_fixture_expired"))
    assert not provider.calls


def test_manual_rotation_switches_verified_runtime_key_atomically(pilot, monkeypatch):
    client, engine, spaces, projects, (first, *_), provider, enable = pilot
    old = enable(0)
    assert client.get(f"{first}/memories").status_code == 200
    replacement = SecretStr("gnf_live_fixture_rotation")
    provider.bound[f"Bearer {replacement.get_secret_value()}"] = provider.names[projects[0]]
    new = uuid4()
    cutoff = utc_now() + timedelta(days=1)
    monkeypatch.setenv(RenderProjectSecrets.variable(new), replacement.get_secret_value())
    args = dict(workspace_id=spaces[0], project_id=projects[0], credential_id=new, key_id=99,
                cutoff=cutoff, secret=replacement, transport=httpx.MockTransport(provider))
    assert register(engine, **args) == RenderProjectSecrets.variable(new)
    assert register(engine, **args) == RenderProjectSecrets.variable(new)
    with Session(engine) as db:
        assert db.get(ProjectCredential, str(old)).status == "retiring"
        assert db.get(ProjectCredential, str(new)).status == "active"
        assert db.get(ProjectCredential, str(new)).version == 2
    monkeypatch.delenv(RenderProjectSecrets.variable(old))
    assert client.get(f"{first}/memories").status_code == 200
