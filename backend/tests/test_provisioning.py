from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models import ProjectCredential, ProvisioningJob, User, WorkspaceProject, utc_now
from backend.app.project_provisioning import IssuedKey, KeyMetadata, ProviderFailure, enqueue_provisioning, enqueue_rotation
from backend.app.provider_secrets import LocalMemorySecretStore
from backend.app.providers import WorkspaceProviders
from backend.app.provisioning_worker import ProvisioningWorker
from test_workspaces import create_workspace, login, workspace_api


class WorkerStopped(BaseException):
    pass


class MockProvider:
    def __init__(self):
        self.keys = []
        self.issued = []
        self.revoked = []
        self.writes = []
        self.issue_hook = None
        self.materialize_error = None
        self.limited = True
        self.healthy = True

    def materialize_space(self, space, *, external_id):
        self.writes.append((space, external_id))
        if self.materialize_error:
            raise self.materialize_error

    def issue_key(self, space, *, name, expires_at):
        metadata = KeyMetadata(len(self.issued) + 1, space, name, expires_at)
        self.issued.append(metadata)
        self.keys.append(metadata)
        if self.issue_hook:
            self.issue_hook()
        return IssuedKey(metadata, SecretStr(f"gnf_live_fixture_{metadata.id}"), "req-issue")

    def list_keys(self, space):
        return [key for key in self.keys if key.space == space]

    def verify_scope(self, space, secret):
        return self.limited and bool(secret.get_secret_value())

    def check_health(self, space, secret):
        return self.healthy

    def revoke_key(self, space, key_id):
        self.revoked.append((space, key_id))
        self.keys = [key for key in self.keys if (key.space, key.id) != (space, key_id)]


@pytest.fixture
def setup(workspace_api):
    client, engine = workspace_api
    user_id = login(client, "provisioner")
    workspace_id = create_workspace(client, "Provisioning")["id"]
    response = client.post(f"/api/workspaces/{workspace_id}/projects", json={"name": "Pilot"})
    assert response.status_code == 201
    return client, engine, user_id, workspace_id, response.json()["id"]


@pytest.fixture
def provision(setup):
    _, engine, *_ = setup
    provider = MockProvider()
    store = LocalMemorySecretStore(profile="demo")
    now = [utc_now() + timedelta(seconds=1)]
    worker = ProvisioningWorker(engine, provider, store, clock=lambda: now[0], lease=timedelta(seconds=30))
    return worker, provider, store, now


def job_for(engine, project_id):
    with Session(engine) as db:
        return db.scalars(select(ProvisioningJob).where(ProvisioningJob.project_id == project_id)
                          .order_by(ProvisioningJob.created_at.desc())).first()


def credentials(engine, project_id):
    with Session(engine) as db:
        return db.scalars(select(ProjectCredential).where(ProjectCredential.project_id == project_id)
                          .order_by(ProjectCredential.version)).all()


def test_project_creates_one_job_and_job_does_not_reveal_provider_metadata(setup):
    client, engine, _, workspace_id, project_id = setup
    job = job_for(engine, project_id)
    assert job.status == "queued" and job.attempt_number == 0
    with Session(engine) as db:
        project = db.get(WorkspaceProject, project_id)
        assert job.target_space == project.provider_space
        assert enqueue_provisioning(db, project_id).id == job.id
        db.add(ProvisioningJob(id=str(uuid4()), project_id=project_id, target_space=project.provider_space))
        with pytest.raises(IntegrityError):
            db.commit()
    response = client.get(f"/api/workspaces/{workspace_id}/projects/{project_id}").json()
    assert response["provider_status"] == "pending_provisioning"
    assert {"provider_space", "secret_ref", "job_id", "provider_key_id"}.isdisjoint(response)


def test_worker_concurrency_and_lease_fences_late_issuer(setup, provision):
    _, engine, *_, project = setup
    worker, provider, store, now = provision
    entered, release = Event(), Event()

    def pause_response():
        entered.set()
        assert release.wait(timeout=10)

    provider.issue_hook = pause_response
    assert worker.run_once(job_id=job_for(engine, project).id)
    other = ProvisioningWorker(engine, provider, store, clock=lambda: now[0])
    with ThreadPoolExecutor(max_workers=2) as executor:
        running = executor.submit(worker.run_once, job_id=job_for(engine, project).id)
        try:
            assert entered.wait(timeout=5)
            assert executor.submit(other.run_once, job_id=job_for(engine, project).id).result(timeout=5) is False
            now[0] += timedelta(seconds=31)
            assert executor.submit(other.run_once, job_id=job_for(engine, project).id).result(timeout=5) is True
            assert len(provider.issued) == len(provider.revoked) == 1
        finally:
            release.set()
        assert running.result(timeout=5)
    assert credentials(engine, project) == []
    assert job_for(engine, project).status == "retryable_failure"


@pytest.mark.parametrize("matches", [0, 1, 2])
def test_lost_response_restart_reconciles_exact_attempt(setup, provision, matches):
    _, engine, *_, project = setup
    worker, provider, store, now = provision
    assert worker.run_once(job_id=job_for(engine, project).id)  # Materialization precedes issuance.

    def crash():
        raise WorkerStopped()

    provider.issue_hook = crash
    with pytest.raises(WorkerStopped):
        worker.run_once(job_id=job_for(engine, project).id)
    pending = job_for(engine, project)
    key = provider.issued[0]
    assert pending.phase == "reconcile" and pending.attempt_id in key.name
    assert store.get(f"project-key/{pending.attempt_id}") is None
    provider.keys = [KeyMetadata(50, key.space, "different-attempt"),
                     KeyMetadata(51, "team_nova", key.name)]
    provider.keys.extend(KeyMetadata(key.id + i, key.space, key.name) for i in range(matches))
    restart = ProvisioningWorker(engine, provider, store, clock=lambda: now[0])
    assert not restart.run_once(job_id=job_for(engine, project).id)
    now[0] += timedelta(seconds=31)
    assert restart.run_once(job_id=job_for(engine, project).id)
    assert len(provider.issued) == 1
    assert len(provider.writes) == 1
    resolved = job_for(engine, project)
    if matches == 1:
        assert provider.revoked == [(key.space, key.id)]
        assert resolved.status == "retryable_failure"
        provider.issue_hook = None
        now[0] += timedelta(seconds=5)
        assert restart.run_once(job_id=job_for(engine, project).id) and restart.run_once(job_id=job_for(engine, project).id)
        assert job_for(engine, project).status == "ready"
        assert provider.issued[-1].name != key.name
    else:
        assert resolved.status == "operator_review" and provider.revoked == []
        assert not restart.run_once(job_id=job_for(engine, project).id)
        with Session(engine) as db:
            assert enqueue_provisioning(db, project).id == pending.id


def test_worker_retry_and_permanent_failure(setup, provision):
    _, engine, *_, project = setup
    worker, provider, _, now = provision
    provider.materialize_error = ProviderFailure(retryable=True, request_id="req-retry")
    assert worker.run_once(job_id=job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.status == "retryable_failure" and job.provider_request_id == "req-retry"
    assert not worker.run_once(job_id=job_for(engine, project).id)
    now[0] += timedelta(seconds=10)
    provider.materialize_error = ProviderFailure(request_id="req-denied")
    assert worker.run_once(job_id=job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.status == "permanently_failed" and job.completed_at is not None
    assert provider.issued == [] and provider.writes[0] == provider.writes[1]


def test_untrusted_exception_and_one_time_secret_are_not_persisted(setup, provision, caplog):
    _, engine, *_, project = setup
    worker, provider, _, _ = provision
    secret = "gnf_live_never_log_me"

    def fail():
        raise RuntimeError(secret)

    assert worker.run_once(job_id=job_for(engine, project).id)
    provider.issue_hook = fail
    assert worker.run_once(job_id=job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.phase == "reconcile" and job.last_error_code == "issuance_uncertain"
    assert secret not in caplog.text
    with engine.connect() as db:
        assert secret not in str(db.execute(text("SELECT * FROM provisioning_job")).all())
    assert credentials(engine, project) == []


def test_verified_credential_rotation_versions_and_revokes_after_switch(setup, provision):
    client, engine, _, workspace, project = setup
    worker, provider, store, now = provision
    assert worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id)
    first = credentials(engine, project)[0]
    assert first.status == "candidate" and first.version == 1
    assert worker.run_once(job_id=job_for(engine, project).id)
    assert credentials(engine, project)[0].status == "active"
    with Session(engine) as db:
        expires_at = now[0] + timedelta(days=7)
        enqueue_rotation(db, project, expires_at=expires_at)
        db.commit()
    assert worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id)
    first, second = credentials(engine, project)
    assert (first.status, second.status, second.version) == ("retiring", "active", 2)
    assert second.requested_expiry == second.confirmed_expiry and provider.revoked == []
    assert worker.run_once(job_id=job_for(engine, project).id)
    assert provider.revoked == [(first.space, first.provider_key_id)] and store.get(first.secret_ref) is None
    assert credentials(engine, project)[0].revoked_at is not None
    assert client.get(f"/api/workspaces/{workspace}/projects/{project}").json()["provider_status"] == "pending_provisioning"
    assert client.get("/api/projects/memora").status_code == 403


def test_failed_scope_or_health_keeps_candidate_unavailable(setup, provision):
    _, engine, *_, project = setup
    worker, provider, _, _ = provision
    provider.healthy = False
    assert worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id)
    assert job_for(engine, project).status == "operator_review"
    assert credentials(engine, project)[0].status == "candidate"


def test_expiry_mismatch_blocks_activation(setup, provision):
    _, engine, *_, project = setup
    worker, _, _, now = provision
    assert worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id)
    with Session(engine) as db:
        candidate = db.scalars(select(ProjectCredential)).one()
        candidate.requested_expiry = now[0] + timedelta(days=7)
        candidate.confirmed_expiry = now[0] + timedelta(days=14)
        db.commit()
    assert worker.run_once(job_id=job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.status == "operator_review" and job.last_error_code == "expiry_mismatch"
    assert credentials(engine, project)[0].status == "candidate"


def test_resolver_authorizes_before_secret_lookup_and_isolates_versions(setup, provision, monkeypatch):
    client, engine, user_id, workspace, project = setup
    worker, _, store, now = provision
    assert worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id)
    outsider_id = login(client, "outsider")
    other_workspace = create_workspace(client, "Other")["id"]
    other_project = client.post(f"/api/workspaces/{other_workspace}/projects", json={"name": "Other"}).json()["id"]
    now[0] = utc_now() + timedelta(seconds=1)
    other_job = job_for(engine, other_project).id
    for _ in range(3):
        assert worker.run_once(job_id=other_job)
    lookups, seen = [], []
    get = store.get

    def traced(reference):
        lookups.append(reference)
        return get(reference)

    def transport(request):
        seen.append((request.headers["X-Geniffy-Space"], request.headers["Authorization"]))
        return httpx.Response(401 if request.url.path.endswith("/denied") else 200, json={})

    monkeypatch.setattr(store, "get", traced)
    resolver = WorkspaceProviders(store, transport=httpx.MockTransport(transport))
    with Session(engine) as db:
        owner, outsider = db.get(User, user_id), db.get(User, outsider_id)
        for actor, target_workspace, target_project in [(outsider, workspace, project),
                                                         (owner, workspace, other_project)]:
            with pytest.raises(HTTPException) as error:
                resolver.for_project(db, actor, target_workspace, target_project)
            assert error.value.status_code == 404
        assert lookups == [] and seen == []
        first = resolver.for_project(db, owner, workspace, project)
        other = resolver.for_project(db, outsider, other_workspace, other_project)
        assert first is resolver.for_project(db, owner, workspace, project)
        assert first.space != other.space
        for path, options in [("/v1/sources?space=team_nova", {}), ("/v1/sources", {"params": {"space": "team_nova"}}),
                              ("/v1/sources", {"body": {"space": "team_nova"}}), ("https://evil.test/v1/me", {})]:
            with pytest.raises(HTTPException) as error:
                first.request("GET", path, **options)
            assert error.value.status_code == 422
        assert seen == []
        first.request("GET", "/v1/sources")
        other.request("GET", "/v1/sources")
        assert seen[0][0] != seen[1][0] and seen[0][1] != seen[1][1]
        with pytest.raises(HTTPException):
            first.request("GET", "/v1/denied")
        replacement = resolver.for_project(db, owner, workspace, project)
        assert replacement is not first and first.client.is_closed
    with Session(engine) as db:
        enqueue_rotation(db, project)
        db.commit()
    now[0] = utc_now() + timedelta(seconds=1)
    assert worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id) and worker.run_once(job_id=job_for(engine, project).id)
    with Session(engine) as db:
        assert resolver.for_project(db, db.get(User, user_id), workspace, project) is not replacement
        assert replacement.client.is_closed
    resolver.close()


def test_local_secret_store_has_no_service_fallback():
    with pytest.raises(ValueError, match="local demo"):
        LocalMemorySecretStore(profile="service")
