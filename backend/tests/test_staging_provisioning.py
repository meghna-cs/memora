from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from backend import provision_geniffy_worker as cli
from backend.app.models import ProvisioningJob, WorkspaceProject, utc_now
from backend.app.provisioning_worker import preflight_job
from backend.app.staging_provisioning import ActivationRejected, StagingApproval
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
    connection = SimpleNamespace(execute=lambda _: SimpleNamespace(one=lambda: identity))
    return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), dispose=lambda: None,
                           connect=lambda: nullcontext(connection))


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


@pytest.mark.parametrize("mismatch", ["missing_job", "workspace", "project", "space", "archived"])
def test_preflight_rejects_invalid_job_binding_without_provider(setup, no_provider, mismatch):
    _, engine, _, workspace, project = setup
    job = job_for(engine, project)
    env = environment(
        uuid4() if mismatch == "missing_job" else job.id,
        uuid4() if mismatch == "workspace" else workspace,
        uuid4() if mismatch == "project" else project,
    )
    if mismatch in {"archived", "space"}:
        with Session(engine) as db:
            row = db.get(WorkspaceProject, project)
            if mismatch == "archived":
                row.archived_at = utc_now()
            else:
                db.delete(db.get(ProvisioningJob, job.id))
                db.flush()
                row.provider_space = f"memora-wp-{uuid4().hex}"
                db.flush()
                db.add(ProvisioningJob(id=job.id, project_id=project, target_space=row.provider_space))
            db.commit()
    approval = StagingApproval.load(env, env["MEMORA_STAGING_JOB_ID"], env["DATABASE_URL"])
    with pytest.raises(ActivationRejected):
        preflight_job(engine, approval)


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
