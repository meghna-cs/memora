import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app


@pytest.fixture
def api():
    sources = {}
    captured = []

    def geniffy(request):
        captured.append(request)
        assert request.headers["X-Geniffy-Space"] == "team_nova"
        path = request.url.path
        if path == "/v1/me":
            return httpx.Response(200, json={"limited": True})
        if path == "/v1/search":
            return httpx.Response(200, json={"memories": []})
        if path == "/v1/context":
            return httpx.Response(200, json={"context": "Test transport evidence"})
        if path == "/v1/memories":
            data = json.loads(request.content)
            item_id = next((key for key, value in sources.items() if value["external_id"] == data["external_id"]),
                           str(len(sources) + 1))
            sources[item_id] = {**data, "id": item_id, "status": "learned"}
            return httpx.Response(201, json={"source": sources[item_id]})
        if path == "/v1/sources":
            query = request.url.params
            items = list(sources.values())
            if "external_id" in query:
                items = [r for r in items if r["external_id"] == query["external_id"]]
            for label in query.get_list("label"):
                name, value = label.split(":", 1)
                items = [r for r in items if r["labels"].get(name) == value]
            return httpx.Response(200, json={"sources": items, "total": len(items)})
        if path.startswith("/v1/sources/"):
            item = sources.get(path.split("/")[3])
            if item is None:
                return httpx.Response(404)
            if request.method == "DELETE":
                del sources[item["id"]]
                return httpx.Response(204)
            return httpx.Response(200, json={"text": item["text"]} if path.endswith("/text") else {"source": item})
        if path == "/v1/memories/42":
            return httpx.Response(403, json={"detail": "sensitive upstream response"})
        if path == "/v1/memories/43" and request.method == "DELETE":
            sources["1"]["text"] = "[forgotten by Geniffy]"
            return httpx.Response(204)
        raise AssertionError(f"Unexpected path {path}")

    with TestClient(create_app(Settings(key="unit-test-key", database_url="sqlite:///:memory:"),
                               transport=httpx.MockTransport(geniffy))) as test_client:
        yield test_client, captured


BASE = "/api/projects/memora"
MEMORY = {"type": "VERIFIED_FIX", "title": "Use the configured asset directory", "summary": "The artifact loaded.",
          "evidence": "Asset check passed.", "source_agent": "Agent A", "source_session": "build-1"}


def test_submission_and_duplicate(api):
    client, captured = api
    invalid = client.post(f"{BASE}/memories", json={**MEMORY, "evidence": ""})
    assert invalid.status_code == 422
    created = client.post(f"{BASE}/memories", json=MEMORY)
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["type"] == "VERIFIED_FIX"
    assert item["source_session"] == "build-1"
    assert client.get(f"{BASE}/memories/{item['id']}").json()["evidence"] == MEMORY["evidence"]
    assert client.get(f"{BASE}/memories", params={"category": "VERIFIED_FIX"}).json()["total"] == 1
    duplicate = client.post(f"{BASE}/memories", json=MEMORY)
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"]
    assert sum(r.method == "POST" and r.url.path == "/v1/memories" for r in captured) == 1
    linked = client.post(f"{BASE}/memories", json={**MEMORY, "source_agent": "Agent B", "source_session": "build-2"})
    assert linked.status_code == 200 and linked.json()["id"] == item["id"]
    assert [source["source_agent"] for source in linked.json()["attributions"]] == ["Agent A", "Agent B"]
    assert client.delete(f"{BASE}/memories/{item['id']}").status_code == 204
    assert client.get(f"{BASE}/memories").json()["total"] == 0


def test_project_isolation(api):
    client, captured = api
    assert client.post("/api/projects", json={"id": "other", "name": "Other", "space": "other-team"}).status_code == 201
    assert client.post("/api/projects", json={"id": "reused", "name": "Reused", "space": "team_nova"}).status_code == 409
    assert client.patch("/api/projects/other", json={"name": "Other repo", "repository": "org/repo"}).json()["space"] == "other-team"
    assert client.patch("/api/projects/other", json={"name": "Bad", "space": "team_nova"}).status_code == 422
    assert client.get("/api/projects/other/memories").status_code == 409
    assert client.get("/api/projects/missing/memories").status_code == 404
    assert client.get("/api/projects/INVALID/memories").status_code == 422
    assert not captured


def test_handoff_update(api):
    client, _ = api
    data = {"task": "Continue artifact verification", "source_agent": "Agent A", "completed": ["Found the config"],
            "failed_attempts": [{"approach": "Change port", "reason": "The error occurs before serving"}],
            "next_steps": ["Verify the production path"]}
    item = client.post(f"{BASE}/handoffs", json=data).json()
    assert client.get(f"{BASE}/handoffs").json()["items"][0]["handoff"]["next_steps"] == data["next_steps"]
    updated = client.patch(f"{BASE}/handoffs/{item['id']}", json={
        **data, "status": "completed", "source_agent": "Changed writer", "receiving_agent": "Agent B",
        "completed": ["Production path verified"], "next_steps": [],
    }).json()
    assert updated["id"] == item["id"]
    assert updated["handoff"]["status"] == "completed"
    assert updated["handoff"]["source_agent"] == "Agent A"
    assert updated["handoff"]["receiving_agent"] == "Agent B" and updated["completed_at"]


def test_safety_and_permission_errors(api, caplog):
    client, _ = api
    secret = "gnf_live_unit_test_private"
    rejected = client.post(f"{BASE}/memories", json={**MEMORY, "details": secret})
    assert rejected.status_code == 422 and secret not in rejected.text
    wrong_origin = client.post(f"{BASE}/memories", json=MEMORY, headers={"Origin": "https://unrelated.example"})
    assert wrong_origin.status_code == 403
    error = client.patch(f"{BASE}/facts/42", json={"text": "Corrected observation"})
    assert error.status_code == 403 and "sensitive upstream response" not in error.text
    status = client.get("/api/geniffy/status").text
    assert "unit-test-key" not in status and "unit-test-key" not in caplog.text


def test_benchmark_comparability(api):
    client, _ = api
    data = {"trial": "run-1", "task": "Artifact resolution", "condition": "off", "seconds": 21,
            "repeated_failures": 1, "attempts": 2, "completed": True}
    assert client.post(f"{BASE}/benchmarks", json=data).status_code == 201
    assert client.post(f"{BASE}/benchmarks", json={**data, "condition": "on", "task": "Changed task"}).status_code == 409
    assert client.post(f"{BASE}/benchmarks", json={**data, "condition": "on"}).status_code == 201
    assert all(row["measurement_source"] == "manual" for row in client.get(f"{BASE}/benchmarks").json())


@pytest.mark.parametrize("route", ["search", "context", "briefing", "dead-ends", "workflows/repo/recall"])
def test_recall_rejects_credentials_before_first_request(api, route):
    client, captured = api
    response = client.post(f"{BASE}/{route}", json={"cue": "token is gnf_live_synthetic_fixture"})
    assert response.status_code == 422 and "synthetic_fixture" not in response.text
    assert not captured


def test_forget_then_delete_redacted_source_is_idempotent(api):
    client, _ = api
    created = client.post(f"{BASE}/memories", json=MEMORY).json()
    source = f"{BASE}/memories/{created['id']}"
    assert client.get(source).json()["summary"] == MEMORY["summary"]
    assert client.delete(f"{BASE}/facts/43").status_code == 204
    assert client.get(source).json()["source_text_unavailable"]
    assert client.get(f"{BASE}/memories").json()["items"][0]["source_text_unavailable"]
    assert client.delete(source).status_code == 204
    assert client.delete(source).status_code == 204


def test_summary_hydration_and_analytics(api):
    client, requests = api
    created = client.post(f"{BASE}/memories", json=MEMORY).json()
    requests.clear()
    assert client.get(f"{BASE}/memories?view=summary").json()["items"][0]["title"] == MEMORY["title"]
    assert all(not request.url.path.endswith("/text") for request in requests)
    assert client.get(f"{BASE}/memories").json()["items"][0]["summary"] == MEMORY["summary"]
    assert client.get(f"{BASE}/memories?category=VERIFIED_FIX").json()["total"] == 1
    assert client.get(f"{BASE}/memories/{created['id']}").json()["evidence"] == MEMORY["evidence"]
    assert sum(request.url.path.endswith("/text") for request in requests) == 1
    requests.clear()
    assert client.get(f"{BASE}/analytics").json()["categories"]["VERIFIED_FIX"] == 1
    assert client.get(f"{BASE}/analytics").json()["categories"]["VERIFIED_FIX"] == 1
    assert [request.url.path for request in requests] == ["/v1/sources"]
    assert client.delete(f"{BASE}/memories/{created['id']}").status_code == 204
    assert client.get(f"{BASE}/analytics").json()["categories"]["VERIFIED_FIX"] == 0


@pytest.mark.parametrize(("kind", "fields"), [
    ("architecture", {"decision": "Use an allowlist", "context": "Limit configuration",
                      "alternatives": ["Open registry"], "tradeoffs": "More setup",
                      "consequences": "Explicit mappings", "state": "accepted"}),
    ("repo", {"component": "Gateway", "entry_point": "app/main.py", "purpose": "Request handling",
              "procedure": ["Start the gateway"], "verification": "Check health", "owner": "Platform"}),
    ("review", {"finding": "Unvalidated input", "trigger": "New route", "expected_change": "Validate body",
                "verification": "Run route tests", "severity": "blocking"}),
    ("incident", {"symptom": "Timeout", "component": "Worker", "root_cause": "Saturated pool",
                  "resolution": "Drain queue", "verification": "No timeout", "prevention": "Bound concurrency",
                  "state": "resolved"}),
])
def test_dedicated_workflow_roundtrip(api, kind, fields):
    client, captured = api
    payload = {"workflow": kind, "title": "Engineering fixture", "source_agent": "Test Agent",
               "source_reference": "test.py", "evidence": "Verified in test", **fields}
    saved = client.post(f"{BASE}/workflows", json=payload)
    assert saved.status_code == 201, saved.text
    records = client.get(f"{BASE}/workflows/{kind}").json()
    assert records["items"][0]["workflow"] == {"kind": kind, "fields": fields}
    assert client.post(f"{BASE}/workflows/{kind}/recall", json={"cue": "Relevant finding"}).status_code == 200
    assert json.loads(captured[-1].content)["labels"] == {"memora_workflow": kind}
    event = client.get(f"{BASE}/retrievals").json()["items"][0]
    assert event["succeeded"] and "cue" not in event
