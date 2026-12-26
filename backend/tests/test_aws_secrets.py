from datetime import timedelta
import sys
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend import provision_geniffy_worker as cli
from backend.app import aws_secrets
from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.models import utc_now
from backend.app.project_provisioning import enqueue_rotation
from backend.app.provider_secrets import SecretStoreError
from backend.app.provisioning_worker import ProvisioningWorker
from test_provisioning import MockProvider, credentials, job_for, setup
from test_workspaces import workspace_api


REGION = "ap-southeast-1"
KMS = f"arn:aws:kms:{REGION}:123456789012:key/00000000-0000-0000-0000-000000000001"
PREFIX = "memora/staging/project-key"
ARN_PREFIX = f"arn:aws:secretsmanager:{REGION}:123456789012:secret:"
VALUE = "gnf_live_offline_aws_fixture"


class SDKError(Exception):
    def __init__(self, code):
        super().__init__(VALUE)
        self.response = {"Error": {"Code": code, "Message": VALUE}}


class ReadTimeoutError(Exception):
    pass


@pytest.fixture
def adapter():
    client = Mock()
    store = aws_secrets.AWSProjectSecrets(environment="staging", region=REGION, prefix=PREFIX,
                                         kms_key_arn=KMS, client=client)
    version = str(uuid4())
    ref = f"project-key/{version}"
    name = f"{PREFIX}/{version}"
    identity = {"Name": name, "ARN": f"{ARN_PREFIX}{name}-AbC123"}
    client.create_secret.return_value = {**identity, "VersionId": version}
    client.describe_secret.return_value = {**identity, "KmsKeyId": KMS, "VersionIdsToStages": {version: ["AWSCURRENT"]}}
    client.get_secret_value.return_value = {**identity, "VersionId": version, "SecretString": VALUE}
    client.delete_secret.return_value = {**identity, "DeletionDate": utc_now() + timedelta(days=7)}
    return store, client, ref, version, identity


def test_deterministic_creation_and_exact_version_read(adapter):
    store, client, ref, version, identity = adapter
    store.put(ref, SecretStr(VALUE))
    client.create_secret.assert_called_once_with(Name=identity["Name"], KmsKeyId=KMS,
                                                 ClientRequestToken=version, SecretString=VALUE)
    assert store.get(ref).get_secret_value() == VALUE
    client.get_secret_value.assert_called_once_with(SecretId=identity["ARN"], VersionId=version)


@pytest.mark.parametrize("fault", [SDKError("ResourceExistsException"), ReadTimeoutError(VALUE)])
def test_lost_create_response_reconciles_the_same_version(adapter, fault):
    store, client, ref, version, identity = adapter
    client.create_secret.side_effect = fault
    store.put(ref, SecretStr(VALUE))
    store.put(ref, SecretStr(VALUE))
    assert client.create_secret.call_count == 2
    assert all(call.kwargs["ClientRequestToken"] == version for call in client.create_secret.call_args_list)
    assert client.get_secret_value.call_count == 2
    client.put_secret_value.assert_not_called()


def test_lost_create_response_without_visible_secret_is_uncertain(adapter):
    store, client, ref, *_ = adapter
    client.create_secret.side_effect = ReadTimeoutError(VALUE)
    client.describe_secret.side_effect = SDKError("ResourceNotFoundException")
    with pytest.raises(SecretStoreError) as failed:
        store.put(ref, SecretStr(VALUE))
    assert failed.value.retryable
    client.get_secret_value.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("VersionIdsToStages", {"different": ["AWSCURRENT"]}), ("Name", "different"),
    ("KmsKeyId", "alias/aws/secretsmanager"), ("ARN", "arn:other"),
])
def test_foreign_name_or_version_cannot_be_adopted_or_deleted(adapter, field, value):
    store, client, ref, *_ = adapter
    client.create_secret.side_effect = SDKError("ResourceExistsException")
    client.describe_secret.return_value[field] = value
    with pytest.raises(SecretStoreError):
        store.put(ref, SecretStr(VALUE))
    with pytest.raises(SecretStoreError):
        store.delete(ref)
    client.get_secret_value.assert_not_called()
    client.delete_secret.assert_not_called()


@pytest.mark.parametrize("field,value", [("VersionId", "different"), ("SecretString", "another-secret")])
def test_conflicting_version_response_or_immutable_value(adapter, field, value):
    store, client, ref, *_ = adapter
    client.create_secret.side_effect = SDKError("ResourceExistsException")
    client.get_secret_value.return_value[field] = value
    with pytest.raises(SecretStoreError) as failed:
        store.put(ref, SecretStr(VALUE))
    assert not failed.value.retryable
    client.put_secret_value.assert_not_called()


@pytest.mark.parametrize(("code", "retryable"), [
    ("AccessDeniedException", False), ("ThrottlingException", True), ("ServiceUnavailableException", True),
])
def test_sdk_errors_are_classified_and_sanitized(adapter, code, retryable, caplog):
    store, client, ref, *_ = adapter
    client.describe_secret.side_effect = SDKError(code)
    with pytest.raises(SecretStoreError) as failed:
        store.get(ref)
    assert failed.value.retryable == retryable
    assert failed.value.__suppress_context__ and VALUE not in str(failed.value)
    assert VALUE not in caplog.text


def test_deletion_retries_and_recognizes_lost_success(adapter):
    store, client, ref, _, identity = adapter
    client.delete_secret.side_effect = SDKError("ThrottlingException")
    with pytest.raises(SecretStoreError) as failed:
        store.delete(ref)
    assert failed.value.retryable
    live = client.describe_secret.return_value
    deleted = {**live, "DeletedDate": utc_now() + timedelta(days=7)}
    client.describe_secret.side_effect = [live, deleted, deleted, deleted]
    client.delete_secret.side_effect = ReadTimeoutError(VALUE)
    store.delete(ref)
    store.delete(ref)
    assert store.get(ref) is None
    assert client.delete_secret.call_count == 2
    client.delete_secret.assert_called_with(SecretId=identity["ARN"], RecoveryWindowInDays=7)


@pytest.mark.parametrize("variable", ["GENIFFY_MASTER_API_KEY", "MEMORA_GENIFFY_OPERATOR_KEY"])
def test_operator_credential_is_outside_project_adapter_and_web_startup(monkeypatch, adapter, variable):
    store, client, *_ = adapter
    for ref in ("memora/staging/operator/geniffy", f"{ARN_PREFIX}memora/staging/operator/geniffy-AbC123",
                f"project-key/../operator/{uuid4()}"):
        with pytest.raises(SecretStoreError):
            store.get(ref)
    assert not client.mock_calls
    monkeypatch.setenv(variable, VALUE)
    with pytest.raises(RuntimeError, match="Worker provisioning credentials") as failed:
        create_app(Settings(profile="service", database_url="sqlite:///:memory:"))
    assert VALUE not in str(failed.value)


def test_aws_configuration_is_environment_bound_and_has_no_fallback(monkeypatch):
    fallback = Mock(side_effect=AssertionError("unexpected Vault fallback"))
    monkeypatch.setattr(cli, "VaultProjectSecrets", fallback)
    env = {"MEMORA_SECRET_STORE": "aws", "AWS_REGION": REGION, "MEMORA_AWS_SECRET_PREFIX": PREFIX,
           "MEMORA_AWS_KMS_KEY_ARN": KMS}
    store, check = cli.project_secrets(env, "staging")
    assert isinstance(store, aws_secrets.AWSProjectSecrets) and check == store.check_new_reference
    for override in ({"MEMORA_AWS_SECRET_PREFIX": "memora/production/project-key"},
                     {"MEMORA_AWS_KMS_KEY_ARN": "alias/aws/secretsmanager"}, {"AWS_REGION": "us-east-1"}):
        with pytest.raises(ValueError):
            cli.project_secrets({**env, **override}, "staging")
    monkeypatch.setattr(aws_secrets, "_new_client", Mock(side_effect=ImportError(VALUE)))
    with pytest.raises(SecretStoreError):
        store.get(f"project-key/{uuid4()}")
    fallback.assert_not_called()


def test_sdk_client_uses_workload_credential_chain_and_bounded_https_defaults(monkeypatch):
    boto = SimpleNamespace(client=Mock())
    config = Mock()
    monkeypatch.setitem(sys.modules, "boto3", boto)
    monkeypatch.setitem(sys.modules, "botocore.config", SimpleNamespace(Config=config))
    assert aws_secrets._new_client(REGION) is boto.client.return_value
    boto.client.assert_called_once_with("secretsmanager", region_name=REGION, config=config.return_value)
    config.assert_called_once_with(connect_timeout=3, read_timeout=5,
                                   retries={"mode": "standard", "total_max_attempts": 2},
                                   ignore_configured_endpoint_urls=True)


def make_worker(engine, provider, sdk, clock):
    store = aws_secrets.AWSProjectSecrets(environment="staging", region=REGION, prefix=PREFIX,
                                         kms_key_arn=KMS, client=sdk)
    return ProvisioningWorker(engine, provider, store, clock=clock, lease=timedelta(seconds=30),
                              check_secret_destination=store.check_new_reference)


def test_failed_aws_probe_blocks_key_issuance(setup):
    _, engine, *_, project = setup
    provider, sdk = MockProvider(), Mock()
    sdk.describe_secret.side_effect = SDKError("ThrottlingException")
    now = utc_now() + timedelta(seconds=1)
    worker = make_worker(engine, provider, sdk, lambda: now)
    job_id = job_for(engine, project).id
    assert worker.run_once(job_id=job_id) and worker.run_once(job_id=job_id)
    job = job_for(engine, project)
    assert (job.status, job.phase, job.last_error_code) == ("retryable_failure", "issue", "secret_store_failed")
    assert not provider.issued
    sdk.create_secret.assert_not_called()


def test_duplicate_worker_and_expired_lease_cannot_issue_after_aws_probe(setup):
    _, engine, *_, project = setup
    provider, sdk = MockProvider(), Mock()
    now = [utc_now() + timedelta(seconds=1)]
    worker = make_worker(engine, provider, sdk, lambda: now[0])
    other = make_worker(engine, provider, sdk, lambda: now[0])
    job_id = job_for(engine, project).id
    assert worker.run_once(job_id=job_id)
    started, finish = Event(), Event()
    outcomes = []

    def describe(**_):
        started.set()
        assert finish.wait(timeout=10)
        raise SDKError("ResourceNotFoundException")

    sdk.describe_secret.side_effect = describe
    thread = Thread(target=lambda: outcomes.append(worker.run_once(job_id=job_id)))
    thread.start()
    try:
        assert started.wait(timeout=5)
        assert other.run_once(job_id=job_id) is False
        now[0] += timedelta(seconds=31)
    finally:
        finish.set()
        thread.join(timeout=5)
    assert outcomes == [False]
    assert not provider.issued
    sdk.create_secret.assert_not_called()


def test_rotation_switches_then_revokes_and_resumes_aws_cleanup_from_checkpoint(setup):
    _, engine, *_, project = setup
    provider, sdk = MockProvider(), Mock()
    now = [utc_now() + timedelta(seconds=1)]
    worker = make_worker(engine, provider, sdk, lambda: now[0])
    saved = {}

    def create_secret(*, Name, KmsKeyId, SecretString, ClientRequestToken):
        entry = {"ARN": f"{ARN_PREFIX}{Name}-AbC123", "Name": Name, "VersionId": ClientRequestToken}
        saved[Name] = (entry, KmsKeyId, SecretString)
        return entry

    def describe_secret(*, SecretId):
        if SecretId not in saved:
            raise SDKError("ResourceNotFoundException")
        entry, key, _ = saved[SecretId]
        return {**entry, "KmsKeyId": key, "VersionIdsToStages": {entry["VersionId"]: ["AWSCURRENT"]}}

    def get_secret_value(*, SecretId, VersionId):
        entry, _, value = next(item for item in saved.values() if item[0]["ARN"] == SecretId)
        assert entry["VersionId"] == VersionId
        return {**entry, "SecretString": value}

    sdk.create_secret.side_effect = create_secret
    sdk.describe_secret.side_effect = describe_secret
    sdk.get_secret_value.side_effect = get_secret_value
    for _ in range(3):
        assert worker.run_once(job_id=job_for(engine, project).id)
    first = credentials(engine, project)[0]
    with Session(engine) as db:
        rotation = enqueue_rotation(db, project, expires_at=now[0] + timedelta(days=7)).id
        db.commit()
    assert worker.run_once(job_id=rotation) and worker.run_once(job_id=rotation)
    assert [row.status for row in credentials(engine, project)] == ["retiring", "active"]
    assert not provider.revoked
    sdk.delete_secret.assert_not_called()

    def delete_secret(*, SecretId, RecoveryWindowInDays):
        assert job_for(engine, project).revoked_key_id == first.provider_key_id
        assert RecoveryWindowInDays == 7
        entry = next(item[0] for item in saved.values() if item[0]["ARN"] == SecretId)
        return {**entry, "DeletionDate": now[0] + timedelta(days=7)}

    sdk.delete_secret.side_effect = SDKError("ThrottlingException")
    assert worker.run_once(job_id=rotation)
    assert job_for(engine, project).revoked_key_id == first.provider_key_id
    sdk.delete_secret.side_effect = delete_secret
    now[0] += timedelta(seconds=10)
    restarted = make_worker(engine, provider, sdk, lambda: now[0])
    assert restarted.run_once(job_id=rotation)
    assert provider.revoked == [(first.space, first.provider_key_id)]
    assert sdk.delete_secret.call_count == 2
    assert [row.status for row in credentials(engine, project)] == ["revoked", "active"]
    with engine.connect() as db:
        records = str(db.execute(text("SELECT * FROM project_credential")).all())
        assert all(value not in records for _, _, value in saved.values())
