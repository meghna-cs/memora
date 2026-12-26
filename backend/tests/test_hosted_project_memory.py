from base64 import urlsafe_b64encode
from contextlib import closing
from datetime import timedelta
import json
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
from pydantic import SecretStr, ValidationError
import pytest
from sqlalchemy.orm import Session

from backend.app import main
from backend.app.config import Settings
from backend.app.models import ProjectCredential, ProvisioningJob, WorkspaceMembership, WorkspaceProjectGrant, utc_now
from backend.app.provider_secrets import RenderProjectSecrets
from backend.register_project_memory import register, RegistrationRejected
from test_hackathon_memory import NOTE, OfflineMemory
from test_hosted_service import HOSTED_DB, ORIGIN, hosted_api, signup


class DashboardProvider(OfflineMemory):
    def __init__(self, *projects):
        super().__init__(*projects)
        self.findings = {space: {"id": index + 1, "status": "open", "title": f"Finding {index + 1}"}
                         for index, space in enumerate(self.names.values())}
        self.lessons = {space: {"id": finding["id"], "status": "current", "title": "Queued lesson"}
                        for space, finding in self.findings.items()}
        self.refuse_decisions = False

    def __call__(self, request):
        space, path = request.headers["X-Geniffy-Space"], request.url.path
        if path in {"/v1/review", "/v1/findings"} or path.startswith(("/v1/findings/", "/v1/lessons/")):
            assert self.bound[request.headers["Authorization"]] == space
            self.calls.append((request.method, space, path))
            finding = self.findings[space]
            if path == "/v1/review":
                items = [self.lessons[space]] if space in self.lessons else []
                return httpx.Response(200, json={"items": items, "waiting": len(items), "drafts": 0})
            if path == "/v1/findings":
                status = "open" if finding["status"] == "open" else "decided"
                return httpx.Response(200, json={
                    "findings": [finding] if status == request.url.params["status"] else [],
                })
            if self.refuse_decisions:
                return httpx.Response(403, json={"error": {"code": "out_of_scope"}})
            action = json.loads(request.content)["action"]
            if path.startswith("/v1/lessons/"):
                assert path == f"/v1/lessons/{self.lessons[space]['id']}/review"
                assert action in ("approve", "reject")
                self.lessons.pop(space)
                return httpx.Response(200, json={"action": action})
            assert path == f"/v1/findings/{finding['id']}/decide"
            finding["status"] = "open" if action == "reopen" else action
            return httpx.Response(200, json=finding)
        if path.startswith("/v1/sources/"):
            assert self.bound[request.headers["Authorization"]] == space
            self.calls.append((request.method, space, path))
            source_id = path.split("/")[3]
            record = next((row for row in self.records[space].values() if row["id"] == source_id), None)
            if record is None:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"text": record["text"]} if path.endswith("/text") else {"source": record})
        response = super().__call__(request)
        if path != "/v1/sources" or response.status_code != 200:
            return response
        labels = [label.split(":", 1) for label in request.url.params.get_list("label")]
        rows = [row for row in response.json()["sources"]
                if all(row["labels"].get(key) == value for key, value in labels)]
        return httpx.Response(200, json={"sources": rows, "total": len(rows), "next": None})


@pytest.fixture
def pilot(hosted_api, monkeypatch):
    config, engine = hosted_api
    config = config.model_copy(update={
        "workspace_memory_store": "postgres-encrypted",
        "project_store_key": SecretStr(urlsafe_b64encode(bytes(32)).decode()),
    })
    provider = None

    def send(request):
        assert provider is not None
        return provider(request)

    transport = httpx.MockTransport(send)
    with TestClient(main.create_app(config, transport=transport), base_url=ORIGIN,
                    headers={"Origin": ORIGIN}, client=("203.0.113.9", 50000)) as client:
        signup(client, "pilot-owner@example.com")
        spaces = [UUID(client.post("/api/workspaces", json={"name": label}).json()["id"])
                  for label in ("MEMORA Pilot", "Second workspace")]
        paths, projects = [], []
        workspaces = (*spaces, spaces[0])
        for workspace, name in zip(workspaces, ("MEMORA Core", "Other workspace project", "Sibling project"), strict=True):
            prefix = f"/api/workspaces/{workspace}/projects"
            response = client.post(prefix, json={"name": name})
            assert response.status_code == 201
            project = UUID(response.json()["id"])
            projects.append(project)
            paths.append(f"{prefix}/{project}")
        provider = DashboardProvider(*projects)

        def enable(index, *, use_key=None):
            credential = uuid4()
            target = projects[index]
            secret = provider.keys[target] if use_key is None else use_key
            register(engine, workspace_id=workspaces[index], project_id=target, credential_id=credential,
                     key_id=41 + index, cutoff=utc_now() + timedelta(days=1), secret=secret, transport=transport)
            monkeypatch.setenv(RenderProjectSecrets.variable(credential), secret.get_secret_value())
            return credential

        yield client, engine, spaces, projects, paths, provider, enable


def test_render_store_requires_hosted_configuration():
    with pytest.raises(ValidationError, match="hosted service"):
        Settings(profile="service", workspace_memory_store="render-env")


@pytest.mark.parametrize("action", ["approve", "reject", "reopen"])
def test_restricted_review_decision_is_unavailable_without_blocking_reads(pilot, action):
    client, _, _, _, paths, provider, enable = pilot
    enable(0)
    space = next(iter(provider.names.values()))
    finding = provider.findings[space]
    if action == "reopen":
        finding["status"] = "reject"
    previous = finding.copy()
    provider.refuse_decisions = True
    path = paths[0]
    result = client.post(f"{path}/review/findings/{finding['id']}", json={"action": action})
    assert result.status_code == 409 and "restricted key" in result.json()["detail"]
    assert finding == previous
    assert client.get(f"{path}/review").status_code == 200
    assert client.get(f"{path}/review/{'decided' if action == 'reopen' else 'findings'}").status_code == 200


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_queue_lessons_can_be_decided_only_in_their_project(pilot, action):
    client, _, _, projects, (core, _, sibling), provider, enable = pilot
    enable(0)
    enable(2)
    space = provider.names[projects[0]]
    lesson_id = provider.lessons[space]["id"]
    endpoint = f"/review/lessons/{lesson_id}"
    assert client.post(f"{sibling}{endpoint}", json={"action": action}).status_code == 404
    assert client.post(f"{core}{endpoint}", json={"action": "reopen"}).status_code == 422
    assert all(method != "POST" for method, _, _ in provider.calls)
    provider.refuse_decisions = True
    assert client.post(f"{core}{endpoint}", json={"action": action}).status_code == 409
    assert client.get(f"{core}/review").json()["waiting"] == 1
    provider.refuse_decisions = False
    result = client.post(f"{core}{endpoint}", json={"action": action})
    assert result.status_code == 200 and result.json() == {"action": action}
    assert client.get(f"{core}/review").json() == {"items": [], "waiting": 0, "drafts": 0}
    assert client.post(f"{core}{endpoint}", json={"action": action}).status_code == 404
    assert provider.findings[space]["status"] == "open"
    assert provider.lessons[provider.names[projects[2]]]["status"] == "current"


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


def test_hosted_search_retains_provider_saved_passages(pilot, monkeypatch):
    client, _, _, _, (first, second, _), provider, enable = pilot
    enable(0)
    enable(1)
    first_space = next(iter(provider.names.values()))
    original = DashboardProvider.__call__

    def fixture_response(self, request):
        response = original(self, request)
        if request.url.path == "/v1/search" and request.headers["X-Geniffy-Space"] == first_space:
            return httpx.Response(200, json={"memories": [], "saved": [{"text": "Pending provider passage."}]})
        return response

    monkeypatch.setattr(DashboardProvider, "__call__", fixture_response)
    assert client.post(f"{first}/search", json={"cue": "pending passage"}).json() == {
        "memories": [], "saved": [{"text": "Pending provider passage."}],
    }
    assert client.post(f"{second}/search", json={"cue": "pending passage"}).json() == {"memories": []}


def test_hosted_edit_updates_original_geniffy_source_only(pilot):
    client, _, _, _, (first, second, _), provider, enable = pilot
    enable(0)
    enable(1)
    original = client.post(f"{first}/memories", json=NOTE).json()
    first_source = f"{first}/memories/{original['id']}"
    second_source = f"{second}/memories/{original['id']}"
    change = {**NOTE, "summary": "The corrected violet manifest is committed.", "source_agent": "New attribution"}
    assert client.patch(second_source, json=change).status_code == 404
    changed = client.patch(first_source, json=change)
    assert changed.status_code == 200
    updated = changed.json()
    assert updated["external_id"] == original["external_id"]
    assert updated["source_agent"] == original["source_agent"]
    assert client.get(f"{first}/memories/{updated['id']}").json()["summary"] == change["summary"]
    assert len(provider.records[next(iter(provider.names.values()))]) == 1


def test_hosted_member_revocation_workspace_mismatch_and_cache(pilot, monkeypatch):
    client, engine, spaces, projects, (first, *_), provider, enable = pilot
    enable(0)
    assert client.get(f"{first}/memories").status_code == 200
    count = len(provider.calls)
    signup(client, "outsider@example.com")
    member = client.get("/api/auth/me").json()["id"]
    with Session(engine) as db:
        membership = WorkspaceMembership(id=str(uuid4()), workspace_id=str(spaces[0]), user_id=member, role="member")
        db.add(membership)
        db.flush()
        db.add(WorkspaceProjectGrant(project_id=str(projects[0]), membership_id=membership.id))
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
    detail = client.get(first).json()
    assert detail["memory_setup"] == "needs_attention"
    assert detail["memory_blocker"] == {
        "expired": "credential_expired", "missing": "secret_missing", "changed": "secret_unreadable",
    }[problem]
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


def test_universal_dashboard_scopes_memory_review_handoffs_and_analytics(pilot):
    client, engine, spaces, projects, (core, other_workspace, sibling), provider, enable = pilot
    for index in range(3):
        enable(index)
    assert client.get(core).json()["memory_configured"] is True
    assert client.get(core).json()["name"] == "MEMORA Core"
    assert client.post(f"{core}/memories", json=NOTE).status_code == 201
    handoff = {
        "source_agent": "Test", "receiving_agent": "Second", "task": "Pilot handoff", "next_steps": ["Verify"],
    }
    response = client.post(f"{core}/handoffs", json=handoff)
    assert response.status_code == 201, response.json()
    identifier = response.json()["id"]
    assert client.get(f"{core}/handoffs").json()["items"][0]["id"] == identifier
    assert client.get(f"{core}/analytics").json()["categories"]["HANDOFF"] == 1
    assert client.post(f"{core}/search", json={"cue": "violet manifest"}).json()["memories"]
    assert client.get(f"{core}/retrievals").json()["sample_size"] == 1
    assert client.get(f"{core}/review").json()["items"][0]["id"] == 1
    for path, finding in ((other_workspace, 2), (sibling, 3)):
        assert client.get(f"{path}/handoffs").json()["items"] == []
        assert client.get(f"{path}/memories/{identifier}").status_code == 404
        assert client.get(f"{path}/analytics").json()["categories"]["HANDOFF"] == 0
        assert client.get(f"{path}/retrievals").json()["sample_size"] == 0
        assert client.post(f"{path}/search", json={"cue": "violet manifest"}).json() == {"memories": []}
        assert client.get(f"{path}/review").json()["items"][0]["id"] == finding
        assert client.post(f"{path}/review/findings/1", json={"action": "approve"}).status_code == 404
    assert client.post(f"{core}/review/findings/1", json={"action": "approve"}).status_code == 200
    assert client.get(f"{core}/review/decided").json()["findings"][0]["status"] == "approve"
    assert client.post(f"{core}/review/findings/1", json={"action": "reopen"}).status_code == 200
    assert client.get(f"{core}/review/findings").json()["findings"][0]["status"] == "open"
    assert client.post(f"{core}/review/findings/1", json={"action": "reject"}).status_code == 200
    assert client.get(f"{core}/review/decided").json()["findings"][0]["status"] == "reject"
    assert provider.findings[provider.names[projects[2]]]["status"] == "open"
    with Session(engine) as db:
        assert all(job.attempt_number == 0 and job.attempt_id is None and job.lease_until is None
                   for job in db.query(ProvisioningJob))
    assert {path for _, _, path in provider.calls}.isdisjoint({"/v1/keys", "/v1/timezone"})


def test_hosted_record_duplicate_handoff_update_workflow_and_benchmark(pilot):
    client, _, _, _, (core, other_workspace, sibling), _, enable = pilot
    for index in range(3):
        enable(index)
    created = client.post(f"{core}/memories", json=NOTE)
    assert created.status_code == 201
    repeated = client.post(f"{core}/memories", json=NOTE)
    assert repeated.status_code == 200
    assert repeated.json()["duplicate"] is True and repeated.json()["id"] == created.json()["id"]

    handoff = {"task": "Verify the manifest", "source_agent": "Test", "next_steps": ["Check it"]}
    saved = client.post(f"{core}/handoffs", json=handoff)
    assert saved.status_code == 201
    source = saved.json()
    path = f"/handoffs/{source['id']}"
    updated = {**handoff, "status": "completed"}
    assert client.patch(f"{sibling}{path}", json=updated).status_code == 404
    completed = client.patch(f"{core}{path}", json=updated)
    assert completed.status_code == 200
    assert completed.json()["handoff"]["status"] == "completed"
    assert completed.json()["external_id"] == source["external_id"]
    assert client.get(f"{core}/handoffs").json()["items"][0]["handoff"]["status"] == "completed"

    workflow = {"workflow": "architecture", "title": "Hosted fixture", "source_agent": "Test",
                "source_reference": "tests/test_hosted_project_memory.py", "evidence": "Isolated test request",
                "decision": "Use a project boundary", "context": "Tenant isolation", "alternatives": ["Shared state"],
                "tradeoffs": "Additional checks", "consequences": "Scoped reads", "state": "accepted"}
    submitted = client.post(f"{core}/workflows", json=workflow)
    assert submitted.status_code == 201, submitted.json()
    assert client.get(f"{core}/workflows/architecture").json()["items"][0]["workflow"]["kind"] == "architecture"
    assert client.get(f"{sibling}/workflows/architecture").json()["items"] == []
    benchmark = {"trial": "isolated-comparison", "task": "Verify the manifest", "condition": "on",
                 "seconds": 4, "repeated_failures": 0, "attempts": 1, "completed": True}
    assert client.post(f"{core}/benchmarks", json=benchmark).status_code == 201
    assert client.get(f"{core}/benchmarks").json()[0]["trial"] == "isolated-comparison"
    assert client.get(f"{other_workspace}/benchmarks").json() == []


def test_project_grant_is_required_and_revoked_before_provider_access(pilot):
    owner, engine, spaces, projects, (core, outside, sibling), provider, enable = pilot
    enable(0)
    member = TestClient(owner.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    with closing(member):
        signup(member, "project-member@example.com")
        user_id = member.get("/api/auth/me").json()["id"]
        with Session(engine) as db:
            db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=str(spaces[0]), user_id=user_id, role="member"))
            db.commit()
        assert owner.put(f"{core}/access/{user_id}").status_code == 204
        assert user_id in owner.get(f"{core}/access").json()
        assert [str(projects[0])] == [project["id"] for project in member.get(core.rsplit("/", 1)[0]).json()]
        assert member.get(f"{core}/memories").status_code == 200
        before = len(provider.calls)
        for unauthorized in (sibling, outside, f"/api/workspaces/{spaces[1]}/projects/{projects[0]}"):
            assert member.get(unauthorized).status_code == 404
            for action in ("memories", "review", "handoffs", "analytics", "retrievals", "benchmarks"):
                assert member.get(f"{unauthorized}/{action}").status_code == 404
            assert member.post(f"{unauthorized}/search", json={"cue": "test"}).status_code == 404
        assert member.post(f"{core}/review/findings/1", json={"action": "approve"}).status_code == 403
        assert member.post(f"{core}/review/lessons/1", json={"action": "approve"}).status_code == 403
        assert owner.delete(f"{core}/access/{user_id}").status_code == 204
        assert member.get(f"{core}/memories").status_code == 404
        assert len(provider.calls) == before
