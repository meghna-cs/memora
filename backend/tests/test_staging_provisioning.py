from contextlib import nullcontext
from hashlib import sha256
import signal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from backend import provision_geniffy_worker as cli
from backend.app.models import ProvisioningJob, WorkspaceProject, utc_now
from backend.app.project_provisioning import ProviderFailure
from backend.app.provisioning_worker import preflight_job
from backend.app.staging_provisioning import ActivationRejected, AutomaticApproval, LocalQueueApproval, StagingApproval
from test_provisioning import credentials, job_for, provision, setup
from test_workspaces import workspace_api


def environment(job_id, workspace_id=None, project_id=None):
    return {
        "MEMORA_PROFILE": "service",
        "MEMORA_PROVISIONING_ENV": "staging",
        "MEMORA_SECRET_STORE": "aws",
        "DATABASE_URL": "postgresql://staging_worker@staging.example.test/staging?sslmode=verify-full",
        "MEMORA_STAGING_JOB_ID": str(job_id),
        "MEMORA_STAGING_WORKSPACE_ID": str(workspace_id or uuid4()),
        "MEMORA_STAGING_PROJECT_ID": str(project_id or uuid4()),
        "MEMORA_STAGING_DATABASE_ID": str(uuid4()),
        "MEMORA_STAGING_DATABASE_HOST": "staging.example.test",
        "MEMORA_STAGING_DATABASE_NAME": "staging",
        "MEMORA_STAGING_DATABASE_ROLE": "staging_worker",
        "MEMORA_MANAGED_GENIFFY_BINDING": str(uuid4()),
    }


def safe_abort(*_args, **_kwargs):
    pytest.fail("Rejected activation must not construct a provider or look up a secret.")


@pytest.fixture
def no_provider(monkeypatch):
    monkeypatch.setattr(cli, "GeniffyProvisioning", safe_abort)
    monkeypatch.setattr(cli, "VaultProjectSecrets", safe_abort)
    monkeypatch.setattr(cli, "AWSProjectSecrets", safe_abort)


def test_no_job_or_production_rejected_before_connecting(monkeypatch, no_provider, capsys):
    monkeypatch.setattr(cli, "create_database_engine", safe_abort)
    job_id = str(uuid4())
    env = environment(job_id)
    with pytest.raises(SystemExit):
        cli.main(["run", "--activate"], env)
    assert "requires --job" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["run", "--activate", "--job", job_id], {**env, "MEMORA_PROVISIONING_ENV": "production"})
    assert "restricted to staging" in capsys.readouterr().err
    assert cli.main(["run", "--activate", "--job", str(uuid4())], env) == 1
    assert "not approved for staging" in capsys.readouterr().err
    assert cli.main(["run", "--activate", "--job", job_id], {
        **env, "DATABASE_URL": env["DATABASE_URL"].replace("staging.example.test", "production.example.test"),
    }) == 1
    assert "approved staging PostgreSQL target" in capsys.readouterr().err


def fake_engine(identity):
    connection = SimpleNamespace(
        execute=lambda _: SimpleNamespace(one=lambda: identity),
        connection=SimpleNamespace(driver_connection=SimpleNamespace(pgconn=SimpleNamespace(ssl_in_use=True))),
    )
    return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), dispose=lambda: None,
                           connect=lambda: nullcontext(connection))


def local_environment():
    return {
        **environment(uuid4()),
        "MEMORA_LOCAL_AUTO_PROVISION": "1",
        "MEMORA_SECRET_STORE": "postgres-encrypted",
        "MEMORA_STAGING_DATABASE_HOST": "memora-smoke-pg",
        "MEMORA_STAGING_DATABASE_NAME": "memora_smoke",
        "MEMORA_STAGING_DATABASE_ROLE": "memora_rollback_web",
        "DATABASE_URL": (
            "postgresql://memora_rollback_web@memora-smoke-pg/memora_smoke"
            "?sslmode=verify-full&sslrootcert=/worker-tls/ca.crt"
            "&sslcert=/worker-tls/client.crt&sslkey=/worker-tls/client.key"
        ),
    }


@pytest.mark.parametrize("replacement", [
    {"MEMORA_LOCAL_AUTO_PROVISION": "0"}, {"PGHOSTADDR": "127.0.0.1"},
    {"MEMORA_STAGING_DATABASE_ROLE": "postgres"}, {"MEMORA_SECRET_STORE": "vault"},
    {"DATABASE_URL": "postgresql://remote.example.test/db?sslmode=verify-full"},
])
def test_local_queue_rejects_unapproved_configuration(monkeypatch, no_provider, replacement):
    monkeypatch.setattr(cli, "create_database_engine", safe_abort)
    assert cli.main(["run-local-queue", "--activate"], {**local_environment(), **replacement}) == 1


def test_local_queue_requires_database_marker_and_both_tls_checks():
    env = local_environment()
    approval = LocalQueueApproval.load(env, env["DATABASE_URL"])
    identity = [approval.database, approval.role, approval.role, f"memora:staging:{approval.database_id}", False, True]
    tls = SimpleNamespace(ssl_in_use=True)
    connection = SimpleNamespace(
        execute=lambda _: SimpleNamespace(one=lambda: identity),
        connection=SimpleNamespace(driver_connection=SimpleNamespace(pgconn=tls)),
    )
    approval.verify_connection(connection)
    tls.ssl_in_use = False
    with pytest.raises(ActivationRejected, match="client TLS"):
        approval.verify_connection(connection)
    tls.ssl_in_use = True
    identity[3] = None
    with pytest.raises(ActivationRejected, match="not the approved staging database"):
        approval.verify_connection(connection)


def test_master_only_configuration_is_exclusive_to_the_disposable_queue():
    key = "gnf_live_offline_fixture"
    env = {"GENIFFY_MASTER_API_KEY": key}
    master, probe = cli.master_configuration(env, local_queue=True)
    assert master.get_secret_value() == key and probe is None
    with pytest.raises(ActivationRejected, match="approved fingerprint"):
        cli.master_configuration(env)
    with pytest.raises(ActivationRejected, match="approved fingerprint"):
        cli.master_configuration({**env, "MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE": "unexpected"}, local_queue=True)


@pytest.mark.parametrize(("column", "value"), [(0, "production"), (1, "other_user"), (2, "different_role"),
                                                (3, None), (3, "memora:production"), (4, True), (5, False)])
def test_connected_database_identity_must_match_before_providers(monkeypatch, no_provider, capsys, column, value):
    job_id = str(uuid4())
    env = environment(job_id)
    approval = StagingApproval.load(env, job_id, env["DATABASE_URL"])
    identity = [approval.database, approval.role, approval.role, f"memora:staging:{approval.database_id}", False, True]
    approval.verify_database(fake_engine(identity))
    identity[column] = value
    monkeypatch.setattr(cli, "create_database_engine", lambda _: fake_engine(identity))
    monkeypatch.setattr(cli, "initialize_database", safe_abort)
    assert cli.main(["run", "--activate", "--job", job_id], env) == 1
    assert "connected database is not the approved staging database" in capsys.readouterr().err


def test_status_needs_no_provider_or_approval(monkeypatch, no_provider, capsys):
    env = {"MEMORA_PROFILE": "service", "MEMORA_PROVISIONING_ENV": "production",
           "DATABASE_URL": "postgresql://example.test/production", "MEMORA_SECRET_STORE": "aws"}
    monkeypatch.setattr(cli, "create_database_engine", lambda _: fake_engine(()))
    monkeypatch.setattr(cli, "initialize_database", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "report", lambda *_: {"queue": {"queued": 1}})
    assert cli.main(["status"], env) == 0
    assert '"queued": 1' in capsys.readouterr().out


def remote_environment():
    return {
        'MEMORA_PROFILE': 'service', 'MEMORA_PROVISIONING_ENV': 'production',
        'MEMORA_AUTO_PROVISION': '1', 'MEMORA_SECRET_STORE': 'postgres-encrypted',
        'MEMORA_AUTO_DATABASE_HOST': 'ep-test.neon.tech', 'MEMORA_AUTO_DATABASE_NAME': 'memora',
        'MEMORA_AUTO_DATABASE_ROLE': 'memora_worker', 'MEMORA_AUTO_DATABASE_ID': str(uuid4()),
        'MEMORA_MANAGED_GENIFFY_BINDING': str(uuid4()),
        'DATABASE_URL': 'postgresql://memora_worker@ep-test.neon.tech/memora?sslmode=verify-full',
    }


@pytest.mark.parametrize('override', [
    {'PGOPTIONS': '-c role=owner'},
    {'MEMORA_AUTO_DATABASE_HOST': 'other.neon.tech'},
    {'DATABASE_URL': 'postgresql://memora_worker@ep-test.neon.tech/memora?sslmode=require'},
])
def test_remote_status_rejects_unapproved_connection(monkeypatch, no_provider, override):
    monkeypatch.setattr(cli, 'create_database_engine', safe_abort)
    assert cli.main(['remote-status'], {**remote_environment(), **override}) == 1


def test_remote_status_checks_live_identity_and_head_without_provider(monkeypatch, no_provider, capsys):
    env = remote_environment()
    identity = ['memora', 'memora_worker', 'memora_worker',
                f"memora:auto:{env['MEMORA_AUTO_DATABASE_ID']}", False]
    engine = fake_engine(identity)
    checked = []
    monkeypatch.setattr(cli, 'create_database_engine', lambda _: engine)
    monkeypatch.setattr(cli, 'initialize_database', lambda _, **kwargs: checked.append(kwargs['require_revision']))
    monkeypatch.setattr(cli, 'report', lambda *_: {'queue': {}, 'expired_leases': 0})
    assert cli.main(['remote-status'], env) == 0
    assert checked == [True]
    assert '"queue": {}' in capsys.readouterr().out

    identity[3] = 'wrong marker'
    assert cli.main(['remote-status'], env) == 1
    assert cli.main(['run-queue', '--activate'], env) == 1
    assert checked == [True]


@pytest.fixture
def remote_worker_cli(monkeypatch, setup, provision):
    _, engine, _, _, project = setup
    worker, provider, store, _ = provision
    env = remote_environment()
    approval = AutomaticApproval.load(env, env["DATABASE_URL"])
    identity = [approval.database, approval.role, approval.role, f"memora:auto:{approval.database_id}", False]
    monkeypatch.setattr(cli, "create_database_engine", lambda _: fake_engine(identity))
    monkeypatch.setattr(cli, "initialize_database", lambda *_, **__: None)
    monkeypatch.setattr(cli, "master_configuration", lambda *_, **__: (None, "fixture"))
    monkeypatch.setattr(cli, "GeniffyProvisioning", lambda _: SimpleNamespace(verify_account=lambda _: None, close=lambda: None))
    monkeypatch.setattr(cli, "project_secrets", lambda *args: (SimpleNamespace(close=lambda: None), None))
    monkeypatch.setattr(cli, "ProvisioningWorker", lambda *_, **__: worker)
    return env, engine, project, worker, provider


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_persistent_worker_stops_promptly_while_idle(remote_worker_cli, monkeypatch, capsys, sig):
    env, engine, project, _, provider = remote_worker_cli
    polls = []
    monkeypatch.setattr(cli, "next_job", lambda *_, **__: polls.append(True))
    monkeypatch.setattr(cli, "sleep", lambda _: signal.raise_signal(sig))
    previous = signal.getsignal(sig)
    assert cli.main(["run-queue", "--activate"], env) == 0
    assert signal.getsignal(sig) == previous
    assert polls == [True] and job_for(engine, project).started_at is None
    assert provider.issued == []
    assert "safe phase boundary" in capsys.readouterr().err


def test_persistent_worker_finishes_issuance_then_drains(remote_worker_cli, monkeypatch, capsys):
    env, engine, project, worker, provider = remote_worker_cli
    identifier = job_for(engine, project).id
    assert worker.run_once(job_id=identifier)  # Materialize so shutdown occurs during issuance.
    polls = []

    def select_job(*_, **__):
        polls.append(True)
        return identifier

    monkeypatch.setattr(cli, "next_job", select_job)
    provider.issue_hook = lambda: signal.raise_signal(signal.SIGTERM)
    assert cli.main(["run-queue", "--activate"], env) == 0
    assert polls == [True] and len(provider.issued) == 1
    pending = job_for(engine, project)
    assert pending.phase == "verify" and pending.status != "ready" and pending.lease_token is None
    assert "safe phase boundary" in capsys.readouterr().err
    assert worker.run_once(job_id=identifier)
    assert job_for(engine, project).status == "ready" and len(provider.issued) == 1


def test_signal_after_selection_prevents_claim(remote_worker_cli, monkeypatch):
    env, engine, project, _, provider = remote_worker_cli
    identifier = job_for(engine, project).id

    def select_during_shutdown(*_, **__):
        signal.raise_signal(signal.SIGTERM)
        return identifier

    monkeypatch.setattr(cli, "next_job", select_during_shutdown)
    assert cli.main(["run-queue", "--activate"], env) == 0
    assert job_for(engine, project).started_at is None and provider.issued == [] and provider.writes == []


@pytest.mark.parametrize("mismatch", ["missing_job", "workspace", "project", "space", "archived", "binding"])
def test_preflight_rejects_invalid_job_binding_without_provider(setup, no_provider, mismatch):
    _, engine, _, workspace, project = setup
    job = job_for(engine, project)
    env = environment(
        uuid4() if mismatch == "missing_job" else job.id,
        uuid4() if mismatch == "workspace" else workspace,
        uuid4() if mismatch == "project" else project,
    )
    with Session(engine) as db, db.begin():
        row = db.get(WorkspaceProject, project)
        if mismatch != "binding":
            row.provider_account_binding = env["MEMORA_MANAGED_GENIFFY_BINDING"]
        if mismatch in {"archived", "space"}:
            if mismatch == "archived":
                row.archived_at = utc_now()
            else:
                db.delete(db.get(ProvisioningJob, job.id))
                db.flush()
                row.provider_space = f"memora-wp-{uuid4().hex}"
                db.flush()
                db.add(ProvisioningJob(id=job.id, project_id=project, target_space=row.provider_space))
    approval = StagingApproval.load(env, env["MEMORA_STAGING_JOB_ID"], env["DATABASE_URL"])
    with pytest.raises(ActivationRejected):
        preflight_job(engine, approval)


@pytest.mark.parametrize("missing", ["GENIFFY_MASTER_API_KEY", "MEMORA_GENIFFY_MASTER_KEY_SHA256", None])
def test_master_pin_fails_closed_without_echo(missing):
    key = "gnf_live_offline_pin_fixture"
    env = {"GENIFFY_MASTER_API_KEY": key, "MEMORA_GENIFFY_MASTER_KEY_SHA256": sha256(key.encode()).hexdigest(),
           "MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE": f"memora-control-{uuid4().hex}"}
    assert cli.master_configuration(env)[0].get_secret_value() == key
    if missing:
        env.pop(missing)
    else:
        env["MEMORA_GENIFFY_MASTER_KEY_SHA256"] = "0" * 64
    with pytest.raises(ActivationRejected) as error:
        cli.master_configuration(env)
    assert key not in str(error.value)


@pytest.mark.parametrize("account_allowed", [True, False])
def test_cli_checks_provider_permission_before_store_or_job(monkeypatch, capsys, account_allowed):
    job = str(uuid4())
    env = environment(job)
    key = "gnf_live_offline_cli_fixture"
    probe = f"memora-control-{uuid4().hex}"
    env.update(GENIFFY_MASTER_API_KEY=key, MEMORA_GENIFFY_MASTER_KEY_SHA256=sha256(key.encode()).hexdigest(),
               MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE=probe)
    approval = StagingApproval.load(env, job, env["DATABASE_URL"])
    identity = (approval.database, approval.role, approval.role, f"memora:staging:{approval.database_id}", False, True)
    calls = []
    monkeypatch.setattr(cli, "create_database_engine", lambda _: fake_engine(identity))
    monkeypatch.setattr(cli, "initialize_database", lambda *_, **__: calls.append("revision"))
    monkeypatch.setattr(cli, "preflight_job", lambda *_: calls.append("project"))

    def account_check(received):
        assert received == probe
        calls.append("account")
        if not account_allowed:
            raise ProviderFailure()

    def make_provider(secret):
        assert secret.get_secret_value() == key
        return SimpleNamespace(verify_account=account_check, close=lambda: None)

    def make_store(*_):
        calls.append("store")
        return SimpleNamespace(close=lambda: None), None

    monkeypatch.setattr(cli, "GeniffyProvisioning", make_provider)
    monkeypatch.setattr(cli, "project_secrets", make_store)
    monkeypatch.setattr(cli, "ProvisioningWorker", lambda *_, **__: SimpleNamespace(
        run_once=lambda **_: calls.append("job"),
    ))
    assert cli.main(["run", "--activate", "--once", "--job", job], env) == (0 if account_allowed else 1)
    assert calls == (["revision", "project", "account", "store", "job"] if account_allowed
                     else ["revision", "project", "account"])
    assert key not in capsys.readouterr().err


def test_rechecks_archive_after_materialization_before_issuing(setup, provision, monkeypatch):
    _, engine, _, _, project = setup
    worker, provider, store, _ = provision
    job_id = job_for(engine, project).id
    assert worker.run_once(job_id=job_id)
    with Session(engine) as db:
        db.get(WorkspaceProject, project).archived_at = utc_now()
        db.commit()
    monkeypatch.setattr(store, "get", safe_abort)
    monkeypatch.setattr(provider, "issue_key", safe_abort)
    with pytest.raises(ActivationRejected, match="Archived projects"):
        worker.run_once(job_id=job_id)
    job = job_for(engine, project)
    assert job.phase == "issue" and job.attempt_number == 0


@pytest.mark.parametrize("lose_response", [False, True])
def test_archived_project_recovers_already_issued_key_without_replacement(setup, provision, monkeypatch, lose_response):
    _, engine, _, _, project = setup
    worker, provider, store, _ = provision
    job_id = job_for(engine, project).id

    def lost():
        raise OSError("fixture lost response")

    provider.issue_hook = lost if lose_response else None
    assert worker.run_once(job_id=job_id)
    assert worker.run_once(job_id=job_id)
    with Session(engine) as db:
        db.get(WorkspaceProject, project).archived_at = utc_now()
        db.commit()
    monkeypatch.setattr(store, "get", safe_abort)
    monkeypatch.setattr(provider, "verify_scope", safe_abort)
    assert worker.run_once(job_id=job_id)
    assert len(provider.issued) == len(provider.revoked) == 1
    assert all(row.status == "revoked" for row in credentials(engine, project))
    assert job_for(engine, project).status == "permanently_failed"
    assert not worker.run_once(job_id=job_id)
