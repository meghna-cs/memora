"""Dispatch durable jobs for a database explicitly approved for automatic provisioning."""

from datetime import timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from .models import ACTIVE_PROVISIONING, ProjectCredential, ProvisioningJob, WorkspaceProject, utc_now
from .project_provisioning import enqueue_provisioning, enqueue_rotation
from .staging_provisioning import ActivationRejected


def next_job(engine, approval, *, existing_jobs_only=False, should_stop=None):
    if approval is None:
        raise ActivationRejected("Automatic dispatch requires an approved account binding.")
    now = utc_now()
    with Session(engine) as db, db.begin():
        approval.verify_connection(db.connection())
        backend = approval.secret_backend
        prefix = approval.reference_prefix
        bound = WorkspaceProject.provider_account_binding == approval.account_binding
        storage_matches = or_(ProvisioningJob.secret_backend == backend, ProvisioningJob.secret_backend.is_(None))
        if backend == "postgres-encrypted":
            storage_matches = or_(ProvisioningJob.secret_backend == backend,
                                  (ProvisioningJob.secret_backend.is_(None)) & (ProvisioningJob.attempt_number == 0))
        if should_stop is not None and should_stop():
            return None
        if not existing_jobs_only:
            _enqueue_missing_work(db, bound, prefix, now, should_stop)
            now = utc_now()
        return db.scalar(select(ProvisioningJob.id).join(
            WorkspaceProject, WorkspaceProject.id == ProvisioningJob.project_id,
        ).where(
            bound,
            ProvisioningJob.status.in_(("queued", "running", "verifying", "retryable_failure")),
            ProvisioningJob.available_at <= now,
            storage_matches,
            or_(ProvisioningJob.lease_until.is_(None), ProvisioningJob.lease_until <= now),
            or_(WorkspaceProject.archived_at.is_(None), ProvisioningJob.phase.in_(("reconcile", "verify", "retire"))),
            ~select(ProjectCredential.id).where(
                ProjectCredential.project_id == WorkspaceProject.id, ProjectCredential.status == "active",
                ~ProjectCredential.secret_ref.startswith(prefix),
            ).exists(),
        ).order_by(ProvisioningJob.available_at, ProvisioningJob.created_at, ProvisioningJob.id).limit(1))


def _enqueue_missing_work(db, bound, prefix, now, should_stop):
    project = db.scalar(select(WorkspaceProject).where(
        bound,
        WorkspaceProject.archived_at.is_(None),
        ~select(ProvisioningJob.id).where(ProvisioningJob.project_id == WorkspaceProject.id).exists(),
        ~select(ProjectCredential.id).where(ProjectCredential.project_id == WorkspaceProject.id).exists(),
    ).order_by(WorkspaceProject.id).limit(1).with_for_update(skip_locked=True))
    if should_stop is not None and should_stop():
        return
    if project is not None:
        enqueue_provisioning(db, project.id)

    rotating = db.scalar(select(WorkspaceProject).join(
        ProjectCredential, ProjectCredential.project_id == WorkspaceProject.id,
    ).where(
        bound,
        WorkspaceProject.archived_at.is_(None), ProjectCredential.status == "active",
        ProjectCredential.secret_ref.startswith(prefix),
        or_(ProjectCredential.requested_expiry <= now + timedelta(days=3),
            ProjectCredential.confirmed_expiry <= now + timedelta(days=3)),
        ~select(ProvisioningJob.id).where(
            ProvisioningJob.project_id == WorkspaceProject.id,
            or_(text(ACTIVE_PROVISIONING), (ProvisioningJob.status == "permanently_failed")
                & (ProvisioningJob.created_at >= ProjectCredential.created_at)),
        ).exists(),
    ).order_by(WorkspaceProject.id).limit(1).with_for_update(of=WorkspaceProject, skip_locked=True))
    if rotating is not None and (should_stop is None or not should_stop()):
        enqueue_rotation(db, rotating.id)
