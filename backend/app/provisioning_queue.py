"""Dispatch durable jobs for a database explicitly approved for automatic provisioning."""

from datetime import timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from .models import ACTIVE_PROVISIONING, ProjectCredential, ProvisioningJob, WorkspaceProject, utc_now
from .project_provisioning import enqueue_provisioning, enqueue_rotation


def next_job(engine, approval):
    now = utc_now()
    with Session(engine) as db, db.begin():
        if approval is not None:
            approval.verify_connection(db.connection())
        backend = approval.secret_backend if approval is not None else None
        prefix = approval.reference_prefix if approval is not None else "project-key/"
        storage_matches = or_(ProvisioningJob.secret_backend == backend, ProvisioningJob.secret_backend.is_(None))
        if backend == "postgres-encrypted":
            storage_matches = or_(ProvisioningJob.secret_backend == backend,
                                  (ProvisioningJob.secret_backend.is_(None)) & (ProvisioningJob.attempt_number == 0))
        project = db.scalar(select(WorkspaceProject).where(
            WorkspaceProject.archived_at.is_(None),
            ~select(ProvisioningJob.id).where(ProvisioningJob.project_id == WorkspaceProject.id).exists(),
            ~select(ProjectCredential.id).where(ProjectCredential.project_id == WorkspaceProject.id).exists(),
        ).order_by(WorkspaceProject.id).limit(1).with_for_update(skip_locked=True))
        if project is not None:
            enqueue_provisioning(db, project.id)

        rotating = db.scalar(select(WorkspaceProject).join(
            ProjectCredential, ProjectCredential.project_id == WorkspaceProject.id,
        ).where(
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
        if rotating is not None:
            enqueue_rotation(db, rotating.id)

        now = utc_now()  # Include a job enqueued during this transaction, including in --once mode.
        return db.scalar(select(ProvisioningJob.id).join(
            WorkspaceProject, WorkspaceProject.id == ProvisioningJob.project_id,
        ).where(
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
