"""Run inside the isolated rollback smoke container, with an offline Geniffy transport."""

from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4
import json
import os

from fastapi.testclient import TestClient
import httpx
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

target = make_url(os.environ["DATABASE_URL"])
assert (target.host, target.database, target.username, target.query.get("sslmode")) == (
    "memora-smoke-pg", "memora_smoke", "memora_rollback_web", "verify-full",
)
assert os.environ.get("MEMORA_SMOKE_RENDER_PROBE") == "1"
owner = make_url(os.environ["MEMORA_ROLLBACK_FIXTURE_OWNER_DSN"])
assert (owner.host, owner.database, owner.username, owner.query.get("sslmode")) == (
    "memora-smoke-pg", "memora_smoke", "memora_smoke", "verify-full",
)

from backend.app import rollback  # noqa: E402
from backend.app.database import create_database_engine  # noqa: E402
from backend.app.geniffy import Geniffy  # noqa: E402
from backend.app.main import create_app  # noqa: E402
from backend.app.models import ProjectCredential, ProvisioningJob, utc_now  # noqa: E402
from backend.app.provider_secrets import RenderProjectSecrets  # noqa: E402

origin = os.environ["FRONTEND_ORIGIN"]
account = {"email": "rollback-owner@example.com", "password": "fixture-only-password"}
note = {"type": "PROJECT_CONTEXT", "title": "Artifact retention", "summary": "Keep the violet manifest.",
        "source_agent": "MEMORA"}
secret = SecretStr("gnf_live_rollback_fixture")
engine = create_database_engine(os.environ["MEMORA_ROLLBACK_FIXTURE_OWNER_DSN"])

# Use the unwrapped historical app only to seed disposable workspace fixtures.
with TestClient(create_app(), base_url=origin, headers={"Origin": origin}) as seed:
    assert seed.post("/api/auth/register", json=account).status_code == 202
    assert seed.post("/api/auth/login", json=account).status_code == 200
    workspace = seed.post("/api/workspaces", json={"name": "Rollback fixtures"}).json()["id"]
    prefix = f"/api/workspaces/{workspace}/projects"
    manual, managed = [UUID(seed.post(prefix, json={"name": name}).json()["id"])
                       for name in ("Manual", "Managed")]

manual_space = f"memora-wp-{manual.hex}"
fixture_id = uuid4()
stored_reference = f"pg-key/{uuid4()}"
os.environ[RenderProjectSecrets.variable(fixture_id)] = secret.get_secret_value()
with Session(engine) as db, db.begin():
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0008_project_memory_access"
    assert db.connection().connection.driver_connection.pgconn.ssl_in_use
    assert db.scalar(text("SELECT count(*) FROM project")) == 0
    for project, key_id, ref in ((manual, 41, RenderProjectSecrets.reference(fixture_id, secret)),
                                 (managed, 42, stored_reference)):
        db.add(ProjectCredential(id=str(uuid4()), project_id=str(project), provider="geniffy",
                                 space=f"memora-wp-{project.hex}", provider_key_id=key_id, secret_ref=ref,
                                 version=1, status="active", requested_expiry=utc_now() + timedelta(days=1)))
    db.execute(text("INSERT INTO project_secret (reference,ciphertext) VALUES (:ref,decode('0102','hex'))"),
               {"ref": stored_reference})
    db.execute(text("INSERT INTO project_mcp_token (id,token_digest,session_digest,project_id,expires_at,revoked_at) "
                    "SELECT :id,:digest,token_hash,:project,expires_at,now() FROM user_session LIMIT 1"),
               {"id": uuid4(), "digest": "a" * 64, "project": managed})
    managed_job = db.query(ProvisioningJob).filter_by(project_id=str(managed)).one()
    managed_job.revoked_key_id = 40

calls, records = [], []


def provider(request):
    assert request.headers["X-Geniffy-Space"] == manual_space
    assert request.headers["Authorization"] == f"Bearer {secret.get_secret_value()}"
    calls.append(request.url.path)
    if request.url.path == "/v1/me":
        return httpx.Response(200, json={"limited": True, "space": manual_space})
    if request.url.path == "/v1/sources":
        return httpx.Response(200, json={"sources": records, "total": len(records), "next": None})
    if request.url.path == "/v1/memories":
        records.append({**json.loads(request.content), "id": "source-fixture", "status": "reading"})
        return httpx.Response(201, json={"source": {"id": "source-fixture", "status": "reading"}})
    if request.url.path == "/v1/search":
        return httpx.Response(200, json={"memories": [{"text": row["text"]} for row in records]})
    raise AssertionError("Unexpected Geniffy request in rollback verification.")


original_init = Geniffy.__init__


def offline(self, key, space, transport=None, **kwargs):
    original_init(self, key, space, httpx.MockTransport(provider), **kwargs)


with patch.object(Geniffy, "__init__", offline), TestClient(
        rollback.app, base_url=origin, headers={"Origin": origin}) as client:
    assert client.get("/api/ready").status_code == 200
    assert client.get(f"{prefix}/{manual}/memories").status_code == 401
    assert client.post("/api/auth/login", json=account).status_code == 200
    assert len(client.get(prefix).json()) == 2
    assert client.get(f"{prefix}/{manual}").json()["memory_configured"] is True
    assert client.get(f"{prefix}/{managed}").status_code == 200
    assert client.get(f"{prefix}/{managed}/memories").status_code == 503
    assert client.post(f"/api/mcp/{workspace}/{managed}", json={}).status_code == 503
    assert client.post(f"{prefix}/{managed}/archive").status_code == 503
    assert client.delete(f"/api/workspaces/{workspace}/members/{uuid4()}").status_code == 503
    assert not calls
    assert client.post(f"{prefix}/{manual}/memories", json=note).status_code == 201
    assert client.get(f"{prefix}/{manual}/memories").json()["items"][0]["title"] == note["title"]
    assert note["summary"] in client.post(f"{prefix}/{manual}/search", json={"cue": "violet"}).json()["memories"][0]["text"]

with engine.connect() as connection:
    assert connection.scalar(text("SELECT count(*) FROM project_credential")) == 2
    assert connection.scalar(text("SELECT encode(ciphertext,'hex') FROM project_secret")) == "0102"
    assert connection.scalar(text("SELECT count(*) FROM project_mcp_token WHERE revoked_at IS NOT NULL")) == 1
    assert connection.scalar(text("SELECT count(*) FROM provisioning_job WHERE revoked_key_id = 40")) == 1
engine.dispose()
print("Rollback verification passed: 0008 startup, readiness, projects, manual save/list/search, write guards, retained records.")
