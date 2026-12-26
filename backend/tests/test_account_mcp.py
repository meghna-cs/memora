from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
import json
from secrets import token_hex
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from backend.app import main
from backend.app.account_mcp import BASE, ENDPOINT
from backend.app.encrypted_secrets import EncryptedProjectSecrets
from backend.app.models import AgentConnection, ProjectCredential, WorkspaceMembership, utc_now
from test_hosted_service import ORIGIN, hosted_api, signup


def register(browser):
    secret = token_hex(32)
    digest = sha256(secret.encode()).hexdigest()
    response = browser.post(BASE, json={"agent": "codex", "token_digest": digest})
    assert response.status_code == 201
    assert digest not in response.text and secret not in response.text
    row = response.json()
    assert row["projects"] == []
    retry = browser.post(BASE, json={"agent": "codex", "token_digest": digest})
    assert retry.status_code == 201 and retry.json()["id"] == row["id"]
    return row["id"], {"Authorization": "Bearer memora_account_" + row["id"] + "." + secret}


def rpc(agent, headers, method, params):
    return agent.post(ENDPOINT, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def initialize(agent, headers):
    reply = rpc(agent, headers, "initialize", {"protocolVersion": "2025-06-18"})
    assert reply.status_code == 200
    headers["Mcp-Session-Id"] = reply.headers["Mcp-Session-Id"]
    assert agent.post(ENDPOINT, headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    assert len(rpc(agent, headers, "tools/list", {}).json()["result"]["tools"]) == 3


def test_account_gateway(hosted_api):
    config, engine = hosted_api
    store_key = SecretStr(urlsafe_b64encode(b"r" * 32).decode())
    config = config.model_validate({**config.model_dump(), "mcp_signing_key": "x" * 43, "max_projects_per_account": 4,
                                    "workspace_memory_store": "postgres-encrypted", "project_store_key": store_key})
    store = EncryptedProjectSecrets(engine, store_key, writable=True)
    secrets, upstream, notes = {}, {}, {}

    def provider(request):
        space = request.headers["X-Geniffy-Space"]
        assert request.headers["Authorization"] == "Bearer " + secrets[space]
        if request.url.path == "/v1/me":
            return httpx.Response(200, json={"limited": True, "space": space})
        if request.url.path == "/v1/sources":
            return httpx.Response(200, json={"sources": [], "total": 0})
        message = json.loads(request.content)
        method = message["method"]
        headers = {}
        if method == "initialize":
            sid = str(uuid4())
            upstream[sid] = space
            headers["Mcp-Session-Id"] = sid
            result = {"protocolVersion": "2025-06-18"}
        else:
            sid = request.headers["Mcp-Session-Id"]
            assert upstream[sid] == space
            if method == "notifications/initialized":
                return httpx.Response(202)
            if method == "tools/list" and "cursor" not in message["params"]:
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"],
                    "result": {"tools": [{"name": "ask"}], "nextCursor": sid}})
            del upstream[sid]
            if method == "tools/list":
                assert message["params"]["cursor"] == sid
                result = {"tools": [{"name": "remember"}, {"name": "search"}, {"name": "fetch"}]}
            else:
                params = message["params"]
                if params["name"] == "remember":
                    notes[space] = params["arguments"]["text"]
                result = {"content": [{"type": "text", "text": notes.get(space, "empty")}]}
        return httpx.Response(200, headers=headers, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

    app = main.create_app(config, transport=httpx.MockTransport(provider))
    with (TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as browser,
          TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other,
          TestClient(app, base_url=ORIGIN) as agent):
        signup(browser, "owner@example.com")
        signup(other, "other@example.com")
        workspace = browser.post("/api/workspaces", json={"name": "team"}).json()["id"]
        base = f"/api/workspaces/{workspace}/projects"
        a, b, c = [browser.post(base, json={"name": name}).json()["id"] for name in "ABC"]
        with Session(engine) as db, db.begin():
            for index, project in enumerate([a, b, c]):
                credential = str(uuid4())
                ref = "pg-key/" + credential
                space = "memora-wp-" + UUID(project).hex
                secrets[space] = "gnf_live_" + token_hex(10)
                store.put_in_transaction(db, ref, SecretStr(secrets[space]))
                db.add(ProjectCredential(id=credential, project_id=project, provider="geniffy", space=space,
                    provider_key_id=index+1, secret_ref=ref, version=1, status="active",
                    requested_expiry=utc_now() + timedelta(days=1)))
        connection, headers = register(browser)
        path = f"{BASE}/{connection}/projects/{workspace}/"
        assert rpc(agent, headers, "tools/list", {}).status_code == 401
        initialize(agent, headers)
        def call(name, args, auth=headers):
            return rpc(agent, auth, "tools/call", {"name": name, "arguments": args})

        def memory(project, name="search", auth=headers):
            return call("call_memory_tool", {"project_id": project, "tool": name,
                        "arguments": {"text": project} if name == "remember" else {}}, auth)

        assert call("list_projects", {}).json()["result"]["content"][0]["text"] == "[]"
        assert other.get(BASE).json() == []
        assert other.put(path + a).status_code == 404
        assert other.delete(BASE + "/" + connection).status_code == 404
        for project in [a, b]:
            assert browser.put(path + project).status_code == 204
        assert len(browser.get(BASE).json()[0]["projects"]) == 2
        new_project = browser.post(base, json={"name": "Later"}).json()["id"]
        assert memory(new_project).status_code == 403
        assert memory(c).status_code == 403
        assert "error" in call("call_memory_tool", {}).json()
        assert "error" in call("call_memory_tool", {"project_id": a, "tool": "fetch", "arguments": {"space": "x"}}).json()
        assert "remember" in call("list_memory_tools", {"project_id": a}).text
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda project: memory(project, "remember"), [a, b]))
        assert all(r.status_code == 200 for r in results)
        for project in [a, b]:
            for method in ("search", "fetch"):
                assert memory(project, method).json()["result"]["content"][0]["text"] == project
        assert not upstream
        assert browser.delete(path + a).status_code == 204
        assert memory(a).status_code == 403 and memory(b).status_code == 200
        second, second_headers = register(other)
        assert rpc(agent, {**second_headers, "Mcp-Session-Id": headers["Mcp-Session-Id"]}, "ping", {}).status_code == 401
        initialize(agent, second_headers)
        other_path = f"{BASE}/{second}/projects/{workspace}/"
        assert other.put(other_path + b).status_code == 404
        assert memory(b, auth=second_headers).status_code == 403
        member = other.get("/api/auth/me").json()["id"]
        with Session(engine) as db, db.begin():
            db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace, user_id=member, role="member"))
        assert browser.put(f"{base}/{b}/access/{member}").status_code == 204
        assert other.put(other_path + b).status_code == 204
        assert memory(b, auth=second_headers).status_code == 200
        assert browser.delete(f"/api/workspaces/{workspace}/members/{member}").status_code == 204
        assert memory(b, auth=second_headers).status_code == 403
        with Session(engine) as db, db.begin():
            db.get(AgentConnection, second).expires_at = utc_now() - timedelta(seconds=1)
        assert call("list_projects", {}, second_headers).status_code == 401
        assert browser.post(f"{base}/{b}/archive").status_code == 200
        assert browser.post(f"{base}/{b}/restore").status_code == 200
        assert memory(b).status_code == 403
        for project in (a, b):
            assert browser.put(path + project).status_code == 204
        assert browser.post("/api/auth/logout").status_code == 204
        assert memory(a).status_code == 200
        assert browser.post("/api/auth/login", json={"email": "owner@example.com", "password": "hosted-test-password"}).status_code == 200
        assert browser.delete(BASE + "/" + connection).status_code == 204
        assert memory(a).status_code == memory(b).status_code == 401
