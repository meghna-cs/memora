import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session

from backend.app.geniffy_provisioning import GeniffyProvisioning, expiry
from backend.app.models import WorkspaceProject, utc_now
from backend.app.project_provisioning import ProviderFailure, enqueue_rotation
from backend.app.provider_secrets import SecretStoreError
from backend.app.provisioning_worker import ProvisioningWorker
from backend.app.vault_secrets import VaultProjectSecrets
from backend.provision_geniffy_worker import main, report
from test_provisioning import credentials, job_for, setup
from test_workspaces import workspace_api


OPERATOR = SecretStr("gnf_live_memora_test_operator")
VAULT_TOKEN = SecretStr("test-vault-token")
KEY = "gnf_live_mock_project_"


class MockHTTP:
    def __init__(self):
        self.provider_calls = []
        self.vault_calls = []
        self.spaces = {}
        self.keys = {}
        self.secrets = {}
        self.issued = 0
        self.lose_issuance = False
        self.lose_bootstrap = False
        self.expiry_override = None
        self.revoke_status = 200
        self.force_scope = None
        self.health_status = 200
        self.store_delete_status = 204

    def geniffy(self, request):
        assert request.url.scheme == "https" and request.url.host == "api.geniffy.com"
        assert request.extensions["timeout"] == {"connect": 4, "read": 12, "write": 8, "pool": 4}
        space = request.headers["X-Geniffy-Space"]
        assert space.startswith("memora-wp-") and space != "team_nova"
        auth = request.headers["Authorization"].removeprefix("Bearer ")
        method, path = request.method, request.url.path
        self.provider_calls.append((method, path, space))

        def reply(status, data):
            return httpx.Response(status, json=data, headers={"X-Request-ID": f"req-{len(self.provider_calls)}"})

        if (method, path) == ("GET", "/v1/timezone"):
            assert auth == OPERATOR.get_secret_value()
            return reply(200, {"space": space})
        if (method, path) == ("GET", "/v1/files"):
            assert auth == OPERATOR.get_secret_value() and request.url.params["prefix"] == "/"
            return reply(200, {"files": [], "total": 0})
        if (method, path) == ("POST", "/v1/memories"):
            assert auth == OPERATOR.get_secret_value()
            body = json.loads(request.content)
            assert body["external_id"].startswith("memora-bootstrap-")
            assert body["labels"] == {"memora_app": "provisioning"}
            self.spaces[space] = {**body, "id": "source-fixture"}
            if self.lose_bootstrap:
                self.lose_bootstrap = False
                raise httpx.ReadTimeout("simulated bootstrap response loss", request=request)
            return reply(201, {"source": {"id": "source-fixture"}})
        if (method, path) == ("POST", "/v1/keys"):
            assert auth == OPERATOR.get_secret_value() and space in self.spaces
            body = json.loads(request.content)
            assert body["space"] == space
            self.issued += 1
            metadata = {"id": self.issued, "name": body["name"], "space": space, "expires_at": body.get("expires_at")}
            if self.expiry_override == "missing":
                metadata.pop("expires_at")
            self.keys[self.issued] = metadata
            if self.lose_issuance:
                self.lose_issuance = False
                raise httpx.ReadTimeout("simulated one-time response loss", request=request)
            return reply(201, {**metadata, "key": f"{KEY}{self.issued}"})
        if (method, path) == ("GET", "/v1/keys"):
            assert auth == OPERATOR.get_secret_value()
            return reply(200, {"keys": [key for key in self.keys.values() if key["space"] == space]})
        if (method, path) == ("GET", "/v1/me"):
            assert auth.startswith(KEY)
            return reply(200, {"limited": True, "space": self.force_scope or space})
        if (method, path) == ("GET", "/v1/sources"):
            if auth.startswith(KEY):
                key = self.keys[int(auth.removeprefix(KEY))]
                if key["space"] != space:
                    return reply(403, {"error": {"code": "out_of_scope"}})
                assert "external_id" in request.url.params
                status = self.health_status
            else:
                assert auth == OPERATOR.get_secret_value()
                status = 200
            source = self.spaces.get(space)
            marker = request.url.params.get("external_id")
            sources = [source] if source and (marker is None or source["external_id"] == marker) else []
            return reply(status, {"sources": sources, "total": len(sources)})
        if method == "DELETE" and path.startswith("/v1/keys/"):
            assert auth == OPERATOR.get_secret_value()
            key_id = int(path.rsplit("/", 1)[1])
            if self.revoke_status != 200 or key_id not in self.keys:
                return reply(self.revoke_status if self.revoke_status != 200 else 404, {"error": "fixture"})
            assert self.keys.pop(key_id)["space"] == space
            return reply(200, {"id": key_id, "space": space, "revoked": True})
        pytest.fail(f"Unexpected mock Geniffy operation {method} {path}")

    def vault(self, request):
        assert request.url.scheme == "https" and request.url.host == "vault.test"
        assert request.headers["X-Vault-Token"] == VAULT_TOKEN.get_secret_value()
        path = request.url.path
        assert "/memora/staging/project-key/" in path
        ref = path.rsplit("/", 1)[1]
        self.vault_calls.append((request.method, path))
        if request.method == "POST":
            assert path.startswith("/v1/kv/data/")
            body = json.loads(request.content)
            assert body["options"] == {"cas": 0} and ref not in self.secrets
            self.secrets[ref] = body["data"]
            return httpx.Response(200, json={"data": {"version": 1}})
        if request.method == "GET":
            assert path.startswith("/v1/kv/data/") and dict(request.url.params) == {"version": "1"}
            if ref not in self.secrets:
                return httpx.Response(404)
            return httpx.Response(200, json={"data": {
                "data": self.secrets[ref], "metadata": {"version": 1, "destroyed": False, "deletion_time": ""},
            }})
        if request.method == "DELETE":
            assert path.startswith("/v1/kv/metadata/")
            if self.store_delete_status != 204:
                return httpx.Response(self.store_delete_status)
            return httpx.Response(204 if self.secrets.pop(ref, None) else 404)
        pytest.fail("Unexpected mock Vault operation")


@pytest.fixture
def worker(setup):
    _, engine, *_, project = setup
    mock = MockHTTP()
    provider = GeniffyProvisioning(OPERATOR, transport=httpx.MockTransport(mock.geniffy))
    store = VaultProjectSecrets("https://vault.test", "kv", "staging", VAULT_TOKEN,
                               transport=httpx.MockTransport(mock.vault))
    clock = [utc_now() + timedelta(seconds=2)]

    def start():
        return ProvisioningWorker(engine, provider, store, clock=lambda: clock[0],
                                  default_key_lifetime=timedelta(days=30))

    try:
        yield start, mock, store, clock
    finally:
        provider.close()
        store.close()


def steps(worker, count, job_id):
    for _ in range(count):
        assert worker.run_once(job_id=job_id)


def test_success_and_rotation_resume_vault_cleanup(setup, worker, caplog):
    client, engine, _, workspace, project = setup
    start, mock, store, clock = worker
    steps(start(), 3, job_for(engine, project).id)
    first = credentials(engine, project)[0]
    assert first.status == "active" and first.requested_expiry == first.confirmed_expiry
    assert job_for(engine, project).provider_request_id == "req-7"
    assert store.get(first.secret_ref).get_secret_value() == f"{KEY}1"
    assert client.get(f"/api/workspaces/{workspace}/projects/{project}").json()["provider_status"] == "pending_provisioning"
    with Session(engine) as db:
        enqueue_rotation(db, project)
        db.commit()
    clock[0] = utc_now() + timedelta(seconds=2)
    steps(start(), 2, job_for(engine, project).id)
    mock.store_delete_status = 503
    steps(start(), 1, job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.status == "retryable_failure" and job.revoked_key_id == first.provider_key_id
    assert job.last_error_code == "secret_store_failed"
    assert [row.status for row in credentials(engine, project)] == ["retiring", "active"]
    assert sum(method == "DELETE" for method, *_ in mock.provider_calls) == 1
    assert client.post(f"/api/workspaces/{workspace}/projects/{project}/archive").status_code == 200
    mock.store_delete_status = 204
    clock[0] += timedelta(seconds=10)
    steps(start(), 1, job_for(engine, project).id)
    assert [row.status for row in credentials(engine, project)] == ["revoked", "active"]
    assert job_for(engine, project).status == "ready"
    assert sum(method == "DELETE" for method, *_ in mock.provider_calls) == 1
    assert store.get(first.secret_ref) is None
    assert KEY not in caplog.text and OPERATOR.get_secret_value() not in caplog.text
    result = json.dumps(report(engine, job.id))
    assert KEY not in result and "secret_ref" not in result
    assert report(engine)["queue"] == {"ready": 2}


def test_lost_issuance_response_reconciles_after_restart(setup, worker):
    _, engine, *_, project = setup
    start, mock, _, clock = worker
    mock.lose_issuance = True
    steps(start(), 2, job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.phase == "reconcile" and job.last_error_code == "issuance_uncertain" and mock.issued == 1
    assert mock.keys and not credentials(engine, project)
    steps(start(), 1, job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.status == "retryable_failure" and job.last_error_code == "orphan_revoked"
    assert [call[:2] for call in mock.provider_calls[-2:]] == [("GET", "/v1/keys"), ("DELETE", "/v1/keys/1")]
    assert mock.issued == 1 and not mock.keys
    clock[0] += timedelta(seconds=10)
    steps(start(), 2, job_for(engine, project).id)
    assert mock.issued == 2 and job_for(engine, project).status == "ready"


def test_lost_bootstrap_reuses_exact_marker_and_restricted_read_is_scoped(setup, worker):
    _, engine, *_, project = setup
    start, mock, store, clock = worker
    mock.lose_bootstrap = True
    job_id = job_for(engine, project).id
    steps(start(), 1, job_id)
    assert job_for(engine, project).status == "retryable_failure"
    clock[0] += timedelta(seconds=10)
    steps(start(), 3, job_id)
    assert [call[:2] for call in mock.provider_calls].count(("POST", "/v1/memories")) == 1
    active = credentials(engine, project)[0]
    assert active.status == "active"
    with pytest.raises(ProviderFailure):
        start().provider.check_health(f"memora-wp-{uuid4().hex}", store.get(active.secret_ref))
    assert mock.issued == 1


def test_managed_candidate_missing_provider_expiry_never_activates(setup, worker):
    _, engine, *_, project = setup
    with Session(engine) as db, db.begin():
        db.get(WorkspaceProject, project).provider_account_binding = str(uuid4())
    start, mock, _, _ = worker
    mock.expiry_override = "missing"
    job_id = job_for(engine, project).id
    steps(start(), 3, job_id)
    assert job_for(engine, project).last_error_code == "expiry_mismatch"
    assert job_for(engine, project).status == "operator_review"
    assert credentials(engine, project)[0].status == "candidate"


@pytest.mark.parametrize("limited, list_status, allowed", [(False, 200, True), (True, 200, False), (False, 403, False)])
def test_master_account_permission_probe_is_read_only(limited, list_status, allowed):
    probe = f"memora-control-{uuid4().hex}"
    calls = []

    def send(request):
        assert request.method == "GET" and request.headers["Authorization"] == f"Bearer {OPERATOR.get_secret_value()}"
        calls.append(request.url.path)
        if request.url.path == "/v1/me":
            assert "X-Geniffy-Space" not in request.headers
            return httpx.Response(200, json={"limited": limited})
        assert request.url.path == "/v1/keys" and request.headers["X-Geniffy-Space"] == probe
        return httpx.Response(list_status, json={"keys": []})

    provider = GeniffyProvisioning(OPERATOR, transport=httpx.MockTransport(send))
    try:
        if allowed:
            provider.verify_account(probe)
        else:
            with pytest.raises(ProviderFailure):
                provider.verify_account(probe)
        assert calls == (["/v1/me"] if limited else ["/v1/me", "/v1/keys"])
    finally:
        provider.close()


@pytest.mark.parametrize("fault", ["wrong_space", "expired", "revocation"])
def test_provider_failures_never_activate_an_unverified_key(setup, worker, fault):
    _, engine, *_, project = setup
    start, mock, _, _ = worker
    if fault == "revocation":
        mock.lose_issuance = True
        mock.revoke_status = 503
    elif fault == "wrong_space":
        mock.force_scope = f"memora-wp-{uuid4().hex}"
    else:
        mock.health_status = 401
    steps(start(), 3, job_for(engine, project).id)
    job = job_for(engine, project)
    assert job.status == "operator_review" and job.provider_request_id
    assert mock.issued == 1 and all(row.status != "active" for row in credentials(engine, project))
    assert not start().run_once(job_id=job_for(engine, project).id)


@pytest.mark.parametrize("response", [
    httpx.Response(201, json={"space": "wrong-space", "key": "gnf_live_never_echo_this"}),
    httpx.Response(201, content='{"id":1,"id":2}', headers={"Content-Type": "application/json"}),
    httpx.Response(201, json={"expires_at": {"invalid": "shape"}}),
    httpx.Response(307, headers={"Location": "https://redirect.test/"}),
])
def test_invalid_key_responses_are_uncertain_and_never_replayed(response):
    project = uuid4()
    seen = []

    def mock(request):
        seen.append(request.url.host)
        return response

    provider = GeniffyProvisioning(OPERATOR, transport=httpx.MockTransport(mock))
    try:
        with pytest.raises(ProviderFailure) as error:
            provider.issue_key(f"memora-wp-{project.hex}", name=f"memora-{project}-{uuid4()}", expires_at=None)
        assert not error.value.issuance_rejected
        assert "gnf_live_" not in str(error.value)
        assert seen == ["api.geniffy.com"]
    finally:
        provider.close()


@pytest.mark.parametrize(("exception", "rejected"), [(httpx.ConnectTimeout, True), (httpx.ReadTimeout, False)])
def test_timeout_classification(exception, rejected):
    project = uuid4()

    def mock(request):
        raise exception("credentials must not be in error text", request=request)

    provider = GeniffyProvisioning(OPERATOR, transport=httpx.MockTransport(mock))
    try:
        with pytest.raises(ProviderFailure) as error:
            provider.issue_key(f"memora-wp-{project.hex}", name=f"memora-{project}-{uuid4()}", expires_at=None)
        assert error.value.issuance_rejected == error.value.retryable == rejected
    finally:
        provider.close()


def test_vault_and_adapter_reject_unsafe_inputs_without_sending_http():
    def unexpected(_request):
        pytest.fail("Unsafe input must not cause HTTP traffic.")

    transport = httpx.MockTransport(unexpected)
    with pytest.raises(ValueError, match="HTTPS"):
        VaultProjectSecrets("http://vault.test", "kv", "staging", VAULT_TOKEN, transport=transport)
    store = VaultProjectSecrets("https://vault.test", "kv", "staging", VAULT_TOKEN, transport=transport)
    provider = GeniffyProvisioning(OPERATOR, transport=transport)
    try:
        with pytest.raises(SecretStoreError):
            store.delete("project-key/../../operator")
        with pytest.raises(ProviderFailure):
            provider.revoke_key("team_nova", 1)
        with pytest.raises(ProviderFailure):
            provider.check_health(f"memora-wp-{uuid4().hex}", OPERATOR)
        with pytest.raises(ProviderFailure):
            provider.verify_scope(f"memora-wp-{uuid4().hex}", None)
    finally:
        provider.close()
        store.close()


def test_expiry_formats_and_inactive_worker(capsys):
    assert expiry("2026-12-25") == datetime(2026, 12, 26, tzinfo=timezone.utc)
    assert expiry("2026-12-26T02:00:00+02:00") == expiry("2026-12-26T00:00:00Z")
    assert expiry(None) is None
    with pytest.raises(ValueError):
        expiry("2026-12-26T00:00:00")
    with pytest.raises(SystemExit) as exc:
        main(["run"], {})
    assert exc.value.code == 2 and "requires --activate" in capsys.readouterr().err
