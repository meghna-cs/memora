import json
from base64 import urlsafe_b64encode
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend import invalidate_restored_access as restore_cli
from backend.app import main
from backend.app.geniffy_provisioning import GeniffyProvisioning
from backend.app.encrypted_secrets import EncryptedProjectSecrets
from backend.app.models import ProjectCredential, ProjectMcpToken, ProjectSecret, ProvisioningJob, UserSession, WorkspaceMembership, utc_now
from backend.app.project_mcp import invalidate_restored_access
from backend.app.project_provisioning import ProviderFailure
from backend.app.provisioning_queue import next_job
from backend.app.provisioning_worker import ProvisioningWorker
from test_geniffy_mcp_transport import EventStream, frame
from test_hosted_service import ORIGIN, hosted_api, signup
from test_provisioning import MockProvider


@pytest.mark.parametrize("confirmation,url", [
    (False, "postgresql://owner@restore.example.com/memora?sslmode=verify-full"),
    (True, "postgresql://owner@restore.example.com/memora?sslmode=require"),
    (True, "postgresql://owner@other.example.com/memora?sslmode=verify-full"),
    (True, "postgresql://owner@restore.example.com/other?sslmode=verify-full"),
])
def test_restore_cli_rejects_unconfirmed_or_unsafe_target_before_connecting(monkeypatch, confirmation, url):
    monkeypatch.setattr(restore_cli, "create_database_engine", lambda _: pytest.fail("Unexpected connection"))
    args = ["--expected-host", "restore.example.com", "--expected-database", "memora"]
    if confirmation:
        args.append("--confirm-offline-restore")
    with pytest.raises(SystemExit) as rejected:
        restore_cli.main(args, {"DATABASE_URL": url})
    assert rejected.value.code == 2


def test_restore_invalidates_replayed_session_and_mcp_token(hosted_api):
    config, engine = hosted_api
    store_key = SecretStr(urlsafe_b64encode(b"r" * 32).decode())
    config = config.model_validate({**config.model_dump(), "mcp_signing_key": "x" * 43,
                                    "workspace_memory_store": "postgres-encrypted", "project_store_key": store_key})
    secrets = EncryptedProjectSecrets(engine, store_key, writable=True)
    calls = []

    def provider(request):
        calls.append(request.url.path)
        if request.url.path == "/v1/me":
            return httpx.Response(200, json={"limited": True, "space": request.headers["X-Geniffy-Space"]})
        if request.url.path == "/v1/sources":
            return httpx.Response(200, json={"sources": [], "total": 0})
        assert request.url.path == "/mcp"
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})

    app = main.create_app(config, transport=httpx.MockTransport(provider))
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as browser, TestClient(app, base_url=ORIGIN) as agent:
        signup(browser, "recovery-owner@example.com")
        workspace = browser.post("/api/workspaces", json={"name": "Recovery"}).json()["id"]
        base = f"/api/workspaces/{workspace}/projects"
        project = browser.post(base, json={"name": "Stored project"}).json()["id"]
        credential_id = str(uuid4())
        reference = f"pg-key/{credential_id}"
        with Session(engine) as db, db.begin():
            secrets.put_in_transaction(db, reference, SecretStr("gnf_live_recovery_fixture"))
            db.add(ProjectCredential(id=credential_id, project_id=project, provider="geniffy",
                                     space=f"memora-wp-{UUID(project).hex}", provider_key_id=31,
                                     secret_ref=reference, version=1, status="active",
                                     requested_expiry=utc_now() + timedelta(days=1)))
        path = f"{base}/{project}"
        token = browser.post(f"{path}/mcp-credential").json()
        old_cookie = browser.cookies.get("__Host-memora_session")

        def connect(grant):
            return agent.post(f"/api/mcp/{workspace}/{project}", headers={"Authorization": f"Bearer {grant}"},
                              json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})

        assert connect(token["token"]).status_code == 200
        with engine.connect() as connection:
            session_snapshot = connection.execute(select(UserSession.__table__)).mappings().one()
            token_snapshot = connection.execute(select(ProjectMcpToken.__table__)).mappings().one()
            ciphertext = connection.scalar(select(ProjectSecret.ciphertext))
        assert browser.delete(f"{path}/mcp-credentials/{token['id']}").status_code == 204
        assert connect(token["token"]).status_code == 401
        assert browser.post("/api/auth/logout").status_code == 204
        with engine.begin() as connection:
            connection.execute(UserSession.__table__.insert().values(**session_snapshot))
            connection.execute(ProjectMcpToken.__table__.insert().values(**token_snapshot))
        browser.cookies.set("__Host-memora_session", old_cookie, domain="memora.example.com", path="/")
        assert browser.get("/api/auth/me").status_code == 200
        assert connect(token["token"]).status_code == 200

        with engine.begin() as connection:
            assert invalidate_restored_access(connection) == (1, 1)
        with engine.begin() as connection:
            assert invalidate_restored_access(connection) == (0, 0)
            assert connection.scalar(select(ProjectSecret.ciphertext)) == ciphertext
            assert connection.scalar(select(ProjectCredential.status)) == "active"
        before_denial = len(calls)
        assert browser.get("/api/auth/me").status_code == 401
        assert connect(token["token"]).status_code == 401
        assert len(calls) == before_denial

        browser.cookies.clear()
        assert browser.post("/api/auth/login", json={"email": "recovery-owner@example.com",
                                                     "password": "hosted-test-password"}).status_code == 200
        new_token = browser.post(f"{path}/mcp-credential").json()["token"]
        assert new_token != token["token"]
        assert connect(new_token).status_code == 200
        assert connect(token["token"]).status_code == 401


@pytest.mark.parametrize("failure", [None, "scope", "existing_key"])
def test_automatic_materialization_verifies_scope_and_existing_keys(failure):
    project = uuid4()
    space = f"memora-wp-{project.hex}"
    calls = []

    def send(request):
        calls.append(request.url.path)
        assert request.headers["X-Geniffy-Space"] == space
        if request.url.path == "/v1/timezone":
            assert request.url.params["space"] == space
            return httpx.Response(200, json={"space": "different" if failure == "scope" else space})
        if request.url.path == "/v1/keys":
            keys = [{"space": space, "id": 1, "name": "existing"}] if failure else []
            return httpx.Response(200, json={"keys": keys})
        assert request.method == "POST" and request.url.path == "/v1/memories"
        assert json.loads(request.content)["space"] == space
        return httpx.Response(201, json={"source": {"id": "bootstrap"}})

    adapter = GeniffyProvisioning(SecretStr("gnf_live_offline_fixture"), automatic=True,
                                  transport=httpx.MockTransport(send))
    try:
        if failure:
            with pytest.raises(ProviderFailure):
                adapter.materialize_space(space, external_id=f"memora-bootstrap-{project}")
            assert "/v1/memories" not in calls
        else:
            adapter.materialize_space(space, external_id=f"memora-bootstrap-{project}")
            assert calls == ["/v1/timezone", "/v1/keys", "/v1/memories"]
    finally:
        adapter.close()


def test_automatic_queue_and_mcp_share_memory_across_clients(hosted_api):
    config, engine = hosted_api
    secret = urlsafe_b64encode(b"f" * 32).decode()
    config = config.model_validate({**config.model_dump(), "mcp_signing_key": "x" * 43,
                                    "workspace_memory_store": "postgres-encrypted", "project_store_key": secret})
    secrets = EncryptedProjectSecrets(engine, SecretStr(secret), writable=True)
    approval = SimpleNamespace(secret_backend="postgres-encrypted", reference_prefix="pg-key/",
                               verify_connection=lambda _: None)
    provider = MockProvider()
    memories = {}
    note_ids = {}
    reads = []
    offline = False

    def send(request):
        space = request.headers["X-Geniffy-Space"]
        with Session(engine) as db:
            active = db.query(ProjectCredential).filter_by(space=space, status="active").one()
            assert request.headers["Authorization"] == f"Bearer {secrets.get(active.secret_ref).get_secret_value()}"
        if request.url.path == "/v1/me":
            return httpx.Response(200, json={"limited": True, "space": space})
        if request.url.path == "/v1/sources":
            reads.append(space)
            return httpx.Response(200, json={"sources": [], "total": 0})
        assert request.url.path == "/mcp" and request.method == "POST"
        if offline:
            raise httpx.ConnectError("offline provider fixture")
        message = json.loads(request.content)
        if message["method"] == "initialize":
            data = frame({"jsonrpc": "2.0", "id": message["id"], "result": {"protocolVersion": "2025-03-26"}})
            return httpx.Response(200, stream=EventStream([data], times_out=True), headers={
                "Content-Type": "text/event-stream", "Mcp-Session-Id": "upstream-fixture",
            })
        if "Mcp-Session-Id" in request.headers:
            assert request.headers["Mcp-Session-Id"] == "upstream-fixture"
        action = message["params"]["name"]
        arguments = message["params"]["arguments"]
        records = memories.setdefault(space, [])
        if action == "remember":
            note = arguments.get("key")
            if (space, note) in note_ids:
                records[note_ids[space, note]] = arguments["text"]
            else:
                if note:
                    note_ids[space, note] = len(records)
                records.append(arguments["text"])
        elif action == "correct":
            records[arguments["id"]] = arguments["text"]
        elif action == "forget":
            records.pop(arguments["id"])
        elif action == "fetch":
            records = records[arguments["id"]]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": records})

    app = main.create_app(config, transport=httpx.MockTransport(send))
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        signup(client, "owner@example.com")
        workspace = client.post("/api/workspaces", json={"name": "Workspace"}).json()["id"]
        base = f"/api/workspaces/{workspace}/projects"
        a, b, c = [client.post(base, json={"name": name}).json()["id"] for name in ("A", "B", "C")]
        assert client.post(f"{base}/{a}/mcp-credential").status_code == 409
        # Exercise both normal enqueue and backfill of an existing project.
        with Session(engine) as db, db.begin():
            db.execute(delete(ProvisioningJob).where(ProvisioningJob.project_id == b))
        def drain(expected):
            steps = 0
            while job := next_job(engine, approval):
                # Each step starts a new worker to exercise persisted state instead of process memory.
                worker = ProvisioningWorker(engine, provider, secrets, default_key_lifetime=timedelta(days=30),
                                            secret_backend="postgres-encrypted")
                assert worker.run_once(job_id=job)
                steps += 1
                assert steps <= expected
            assert steps == expected

        drain(9)
        drain(0)
        assert {item[0] for item in provider.writes} == {f"memora-wp-{UUID(value).hex}" for value in (a, b, c)}
        assert len(provider.keys) == 3
        with Session(engine) as db, db.begin():
            assert db.query(ProjectSecret).count() == 3
            original = db.query(ProjectCredential).filter_by(project_id=c, status="active").one()
            old_key, old_reference = original.provider_key_id, original.secret_ref
            original.requested_expiry = utc_now() + timedelta(days=2)
        drain(3)
        assert provider.revoked == [(f"memora-wp-{UUID(c).hex}", old_key)]
        assert secrets.get(old_reference) is None
        assert all(row["mcp_available"] for row in client.get(base).json())
        assert client.get(f"{base}/{a}/memories").status_code == 200
        warm_reads = len(reads)
        assert warm_reads > 0 and client.get(f"{base}/{a}/memories").status_code == 200
        assert len(reads) == warm_reads

        first, second = [client.post(f"{base}/{project}/mcp-credential").json()["token"] for project in (a, b)]
        endpoint_a, endpoint_b = [f"/api/mcp/{workspace}/{project}" for project in (a, b)]

        def call(agent, endpoint, token, name, arguments=None, **headers):
            payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments or {}}}
            return agent.post(endpoint, json=payload, headers={"Authorization": f"Bearer {token}", **headers})

        with TestClient(app, base_url=ORIGIN) as chat_one, TestClient(app, base_url=ORIGIN) as chat_two:
            init = chat_one.post(endpoint_a, headers={"Authorization": f"Bearer {first}"},
                                 json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            session = init.headers["Mcp-Session-Id"]
            assert session != "upstream-fixture"
            assert client.get(f"{base}/{a}/mcp-credentials").json()[0]["connected_at"] is not None
            saved = call(chat_one, endpoint_a, first, "remember", {"text": "Verified fix from chat one"},
                         **{"Mcp-Session-Id": session})
            assert saved.status_code == 200
            assert call(chat_two, endpoint_a, first, "search").json()["result"] == ["Verified fix from chat one"]
            assert call(chat_two, endpoint_a, first, "fetch", {"id": 0}).json()["result"] == "Verified fix from chat one"
            assert call(chat_two, endpoint_a, first, "remember", {"key": "handoff", "text": "Handoff: failed restart; next run the test"}).status_code == 200
            result = call(chat_two, endpoint_a, first, "remember", {"key": "handoff", "text": "Handoff: test passed"}).json()["result"]
            assert result == ["Verified fix from chat one", "Handoff: test passed"]
            assert call(chat_two, endpoint_a, first, "correct", {"id": 1, "text": "Handoff: test passed twice"}).json()["result"][-1] == "Handoff: test passed twice"
            assert call(chat_two, endpoint_a, first, "forget", {"id": 1}).json()["result"] == ["Verified fix from chat one"]
            assert call(chat_two, endpoint_b, second, "search").json()["result"] == []
            assert call(chat_two, endpoint_b, second, "search", **{"Mcp-Session-Id": session}).status_code == 401
            assert call(chat_two, endpoint_b, first, "search").status_code == 401
            assert call(chat_two, endpoint_a, first, "search", {"space": "other"}).status_code == 400
            offline = True
            assert call(chat_two, endpoint_a, first, "search").status_code == 503
            offline = False
            assert call(chat_two, endpoint_a, first, "search").status_code == 200
            extra = client.post(f"{base}/{a}/mcp-credential").json()
            assert client.delete(f"{base}/{a}/mcp-credentials/{extra['id']}").status_code == 204
            assert call(chat_two, endpoint_a, extra["token"], "search").status_code == 401
            expired = client.post(f"{base}/{b}/mcp-credential").json()
            with Session(engine) as db, db.begin():
                row = db.get(ProjectMcpToken, expired["id"])
                assert row.token_digest == sha256(expired["token"].encode()).hexdigest()
                row.expires_at = utc_now() - timedelta(seconds=1)
            assert call(chat_two, endpoint_b, expired["token"], "search").status_code == 401
            with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as collaborator:
                signup(collaborator, "collaborator@example.com")
                collaborator_id = collaborator.get("/api/auth/me").json()["id"]
                assert collaborator.post(f"{base}/{b}/mcp-credential").status_code == 404
                membership_id = str(uuid4())
                with Session(engine) as db, db.begin():
                    db.add(WorkspaceMembership(id=membership_id, workspace_id=workspace,
                                               user_id=collaborator_id, role="member"))
                grant = collaborator.post(f"{base}/{b}/mcp-credential").json()["token"]
                assert call(chat_two, endpoint_b, grant, "search").status_code == 200
                assert client.delete(f"/api/workspaces/{workspace}/members/{collaborator_id}").status_code == 204
                with Session(engine) as db, db.begin():
                    db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace,
                                               user_id=collaborator_id, role="member"))
                assert call(chat_two, endpoint_b, grant, "search").status_code == 401
            assert client.post(f"{base}/{a}/archive").status_code == 200
            assert client.post(f"{base}/{a}/restore").status_code == 200
            assert call(chat_two, endpoint_a, first, "search").status_code == 401
            assert client.post("/api/auth/logout").status_code == 204
            assert call(chat_two, endpoint_b, second, "search").status_code == 401
