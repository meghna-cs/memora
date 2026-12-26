from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.orm import sessionmaker

from .geniffy import safe_request_id
from .models import ProjectCredential, ProvisioningJob, Workspace, WorkspaceProject, as_utc, utc_now
from .project_provisioning import ProviderFailure, ProvisioningProvider
from .provider_secrets import SecretStore, SecretStoreError
from .staging_provisioning import ActivationRejected, LocalQueueApproval


def provisioning_project(db, job, approval=None, *, lock=False):
    if job is None:
        raise ActivationRejected("The approved provisioning job does not exist.")
    query = select(WorkspaceProject).join(Workspace, Workspace.id == WorkspaceProject.workspace_id).where(
        WorkspaceProject.id == job.project_id,
    )
    if lock:
        # Serialize against archive/restore, while allowing credential FK checks.
        query = query.with_for_update(of=WorkspaceProject, key_share=True)
    project = db.scalar(query)
    if (project is None or project.provider_space != job.target_space
            or job.target_space != f"memora-wp-{UUID(job.project_id).hex}"
            or approval is not None and not approval.allows_project(db, job, project)):
        raise ActivationRejected("The job does not match its approved workspace, project, and reserved space.")
    if job.phase in {"reconcile", "verify"} and (
        not job.attempt_id or job.provider_key_name != f"memora-{job.project_id}-{job.attempt_id}"
    ):
        raise ActivationRejected("The job does not have a valid persisted issuance attempt.")
    return project


class ArchivedProjectRejected(ActivationRejected):
    pass


def check_archival(project, phase):
    if project.archived_at is not None and phase in {"materialize", "issue"}:
        raise ArchivedProjectRejected("Archived projects cannot start provisioning or issue keys.")


def preflight_job(engine, approval):
    with sessionmaker(engine)() as db:
        job = db.get(ProvisioningJob, approval.job_id)
        project = provisioning_project(db, job, approval)
        check_archival(project, job.phase)


def sqlite_writer(db):
    connection = db.connection()
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")


class ProvisioningWorker:
    """Process one durable step at a time. No live provider is registered by the app."""

    def __init__(self, engine, provider: ProvisioningProvider, secrets: SecretStore, *,
                 clock: Callable[[], datetime] = utc_now, lease=timedelta(minutes=2), max_failures=5,
                 default_key_lifetime: timedelta | None = None, approval=None,
                 check_secret_destination: Callable[[str], None] | None = None, secret_backend=None):
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.provider = provider
        self.secrets = secrets
        self.clock = clock
        self.lease = lease
        self.max_failures = max_failures
        self.default_key_lifetime = default_key_lifetime
        self.approval = approval
        self.check_secret_destination = check_secret_destination
        self.secret_backend = secret_backend
        self.reference_prefix = getattr(secrets, "reference_prefix", "project-key/")

    def run_once(self, *, job_id, should_stop=None) -> bool:
        if should_stop is not None and should_stop():
            return False
        if not job_id or self.approval is not None and not self.approval.allows_job(job_id):
            raise ActivationRejected("An explicitly approved job is required.")
        job, phase = self._claim(job_id, should_stop)
        if job is None:
            return False
        try:
            with self.sessions.begin() as guard:
                if self.approval is not None:
                    self.approval.verify_connection(guard.connection())
                project = provisioning_project(guard, job, self.approval, lock=True)
                current = guard.get(ProvisioningJob, job.id)
                if current is None or current.lease_token != job.lease_token or as_utc(current.lease_until) <= self.clock():
                    return False
                provisioning_project(guard, current, self.approval)
                check_archival(project, phase)
                if phase == "materialize":
                    trace = self.provider.materialize_space(job.target_space, external_id=f"memora-bootstrap-{job.project_id}")
                    self._finish(job, "queued", phase="issue", request_id=trace)
                elif phase == "issue":
                    if self.check_secret_destination is not None:
                        self._check_destination(job)
                        guard.refresh(current)
                        if current.lease_token != job.lease_token or as_utc(current.lease_until) <= self.clock():
                            return False
                    self._issue(job)
                elif phase == "reconcile" or phase == "verify" and project.archived_at is not None:
                    phase = "reconcile"
                    self._reconcile(job, archived=project.archived_at is not None)
                elif phase == "verify":
                    self._verify(job, require_confirmed_expiry=project.provider_account_binding is not None)
                elif phase == "retire":
                    self._retire(job)
        except ActivationRejected:
            # A rejected dispatch has made no external call. Leave the durable
            # issuance marker in place so a restart cannot speculate about it.
            raise
        except ProviderFailure as error:
            failure = error
        except SecretStoreError as error:
            failure = ProviderFailure(retryable=error.retryable, code="secret_store_failed")
        except Exception:
            # Provider/client/storage exceptions can contain secrets in their messages.
            # An unexpected error during issuance still leaves the reconcile marker.
            failure = ProviderFailure()
        else:
            return True
        # If writing the failure record itself fails, there is no chained provider exception.
        self._failure(job, phase, failure)
        return True

    def _claim(self, job_id, should_stop=None):
        with self.sessions.begin() as db:
            sqlite_writer(db)
            if self.approval is not None:
                self.approval.verify_connection(db.connection())
            now = self.clock()
            query = select(ProvisioningJob).where(
                ProvisioningJob.status.in_(("queued", "running", "verifying", "retryable_failure")),
                ProvisioningJob.available_at <= now,
                or_(ProvisioningJob.lease_until.is_(None), ProvisioningJob.lease_until <= now),
            )
            query = query.where(ProvisioningJob.id == job_id)
            job = db.scalar(query.order_by(ProvisioningJob.available_at, ProvisioningJob.created_at, ProvisioningJob.id)
                            .limit(1).with_for_update(skip_locked=True))
            if job is None or should_stop is not None and should_stop():
                return None, None
            if (job.secret_backend is not None and job.secret_backend != self.secret_backend
                    or self.secret_backend == "postgres-encrypted" and job.secret_backend is None and job.attempt_number):
                raise ActivationRejected("The job belongs to a different credential store.")
            job.secret_backend = self.secret_backend
            phase = job.phase
            project = provisioning_project(db, job, self.approval)
            check_archival(project, phase)
            if phase == "issue":
                job.attempt_number += 1
                job.attempt_id = str(uuid4())
                job.provider_key_name = f"memora-{job.project_id}-{job.attempt_id}"
                job.revoked_key_id = None
                if job.requested_expiry is None and self.default_key_lifetime is not None:
                    job.requested_expiry = (now + self.default_key_lifetime).replace(microsecond=0)
                # Commit before sending POST. A dead worker can only be resumed at
                # reconciliation, even if it died before sending the request.
                job.phase = "reconcile"
            job.lease_token = str(uuid4())
            job.lease_until = now + self.lease
            job.started_at = job.started_at or now
            job.updated_at = now
            job.status = "verifying" if phase in {"verify", "retire"} else "running"
            return job, phase

    def _candidate(self, job):
        with self.sessions() as db:
            candidate = db.get(ProjectCredential, job.attempt_id)
        if candidate is not None and (candidate.project_id != job.project_id or candidate.space != job.target_space
                                      or candidate.provider != "geniffy" or candidate.secret_ref != self._reference(job)
                                      or candidate.status != "candidate"):
            raise ActivationRejected("The issuance candidate does not match the approved project and reference.")
        return candidate

    def _owned(self, db, job):
        sqlite_writer(db)
        current = db.scalar(select(ProvisioningJob).where(ProvisioningJob.id == job.id).with_for_update())
        if current.lease_token == job.lease_token and as_utc(current.lease_until) > self.clock():
            return current
        return None

    def _update(self, job, status, *, phase=None, code=None, message=None, request_id=None, retry_count=0):
        now = self.clock()
        job.status = status
        job.phase = phase or job.phase
        job.last_error_code, job.last_error_message = code, message
        job.provider_request_id = safe_request_id(request_id) or job.provider_request_id
        job.available_at = now + timedelta(seconds=min(300, 2 ** min(retry_count, 9))) if retry_count else now
        job.failure_count = retry_count
        job.updated_at = now
        job.lease_token = job.lease_until = None
        if status in {"ready", "permanently_failed"}:
            job.completed_at = now

    def _finish(self, job, status, **changes):
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is not None:
                self._update(current, status, **changes)

    def _failure(self, job, phase, failure):
        count = job.failure_count + 1
        if phase == "issue" and not failure.issuance_rejected:
            self._finish(job, "queued", phase="reconcile", code="issuance_uncertain",
                         message="Key issuance could not be confirmed.", request_id=failure.request_id)
            return
        if failure.retryable and count < self.max_failures:
            self._finish(job, "retryable_failure", phase=phase, code=failure.code or "provider_unavailable",
                         message="The provisioning operation will be retried.", request_id=failure.request_id,
                         retry_count=count)
            return
        # Reconciliation, verification and retirement may still have a remote key.
        status = "operator_review" if phase in {"reconcile", "verify", "retire"} else "permanently_failed"
        self._finish(job, status, code=failure.code or "provider_operation_failed",
                     message="The provisioning operation could not be completed.", request_id=failure.request_id)

    def _reference(self, job):
        return f"{self.reference_prefix}{job.attempt_id}"

    def _check_destination(self, job):
        try:
            self.check_secret_destination(self._reference(job))
        except SecretStoreError as error:
            raise ProviderFailure(retryable=error.retryable, issuance_rejected=True,
                                  code="secret_store_failed") from None

    def _delete_secret(self, db, reference):
        if delete_in_transaction := getattr(self.secrets, "delete_in_transaction", None):
            delete_in_transaction(db, reference)
        else:
            self.secrets.delete(reference)

    def _issue(self, job):
        if job.requested_expiry is not None and as_utc(job.requested_expiry) <= self.clock():
            raise ProviderFailure(issuance_rejected=True, code="requested_expiry_passed")
        if isinstance(self.approval, LocalQueueApproval) and self.provider.list_keys(job.target_space):
            self._finish(job, "operator_review", phase="reconcile", code="existing_provider_keys",
                         message="The local project already has provider keys. Review them before issuing.")
            return
        response = self.provider.issue_key(job.target_space, name=job.provider_key_name,
                                           expires_at=as_utc(job.requested_expiry) if job.requested_expiry else None)
        key = response.metadata
        if (key.space != job.target_space or key.name != job.provider_key_name
                or type(key.id) is not int or key.id <= 0 or not response.secret.get_secret_value()):
            self._finish(job, "queued", phase="reconcile", code="invalid_issuance",
                         message="The key response could not be validated.", request_id=response.request_id)
            return
        reference = self._reference(job)
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is None:
                return
            version = db.scalar(select(func.max(ProjectCredential.version)).where(
                ProjectCredential.project_id == job.project_id,
            )) or 0
            try:
                if put_in_transaction := getattr(self.secrets, "put_in_transaction", None):
                    put_in_transaction(db, reference, response.secret)
                else:
                    self.secrets.put(reference, response.secret)
            except SecretStoreError:
                # The key already exists remotely. The response ID helps reconcile it.
                raise ProviderFailure(request_id=response.request_id) from None
            db.add(ProjectCredential(id=job.attempt_id, project_id=job.project_id, provider="geniffy",
                                     space=job.target_space, provider_key_id=key.id, secret_ref=reference,
                                     version=version + 1, requested_expiry=job.requested_expiry,
                                     confirmed_expiry=key.expires_at, status="candidate"))
            self._update(current, "verifying", phase="verify", request_id=response.request_id)

    def _reconcile(self, job, *, archived=False):
        candidate = self._candidate(job)
        key_id = job.revoked_key_id
        if key_id is None:
            matching = [key for key in self.provider.list_keys(job.target_space)
                        if key.name == job.provider_key_name]
            if (len(matching) != 1 or matching[0].space != job.target_space
                    or type(matching[0].id) is not int or matching[0].id <= 0):
                self._finish(job, "operator_review", code="orphan_unresolved",
                             message="No single key could be identified for this exact space and attempt.")
                return
            key_id = matching[0].id
        if candidate and candidate.provider_key_id != key_id:
            self._finish(job, "operator_review", code="orphan_mismatch",
                         message="Key metadata did not match the stored credential.")
            return
        if not self._confirm_revocation(job, key_id):
            return
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is not None:
                self._delete_secret(db, self._reference(job))
                if candidate is not None:
                    stored = db.get(ProjectCredential, job.attempt_id)
                    stored.status, stored.revoked_at = "revoked", self.clock()
                count = job.attempt_number
                status = "permanently_failed" if archived else (
                    "retryable_failure" if count < self.max_failures else "operator_review"
                )
                self._update(current, status, phase="issue", code="orphan_revoked",
                             message="The orphaned key was revoked.", retry_count=count)

    def _verify(self, job, *, require_confirmed_expiry=False):
        candidate = self._candidate(job)
        secret = self.secrets.get(candidate.secret_ref) if candidate else None
        if secret is None:
            self._finish(job, "queued", phase="reconcile", code="candidate_secret_missing",
                         message="The credential secret is unavailable.")
            return
        confirmed = candidate.confirmed_expiry
        requested = candidate.requested_expiry
        if ((require_confirmed_expiry and (requested is None or confirmed is None))
                or (requested is not None and as_utc(requested) <= self.clock())
                or (confirmed is not None and (as_utc(confirmed) <= self.clock()
                                               or requested and as_utc(confirmed) != as_utc(requested)))):
            self._finish(job, "operator_review", code="expiry_mismatch",
                         message="The provider expiry is missing, expired, or mismatched.")
            return
        if not (self.provider.verify_scope(job.target_space, secret)
                and self.provider.check_health(job.target_space, secret)):
            self._finish(job, "operator_review", code="scope_unverified",
                         message="The key did not pass restriction and scoped health checks.")
            return
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is None:
                return
            previous = db.scalar(select(ProjectCredential).where(
                ProjectCredential.project_id == job.project_id, ProjectCredential.status == "active",
            ))
            if previous is not None:
                previous.status = "retiring"
                db.flush()
            db.get(ProjectCredential, candidate.id).status = "active"
            self._update(current, "verifying" if previous else "ready", phase="retire" if previous else "verify")

    def _retire(self, job):
        with self.sessions() as db:
            previous = db.scalars(select(ProjectCredential).where(
                ProjectCredential.project_id == job.project_id, ProjectCredential.status == "retiring",
            )).one()
        if (previous.space != job.target_space or previous.provider != "geniffy"
                or previous.secret_ref != f"{self.reference_prefix}{previous.id}"):
            raise ActivationRejected("The retiring credential does not match the approved project and reference.")
        if not self._confirm_revocation(job, previous.provider_key_id):
            return
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is not None:
                self._delete_secret(db, previous.secret_ref)
                stored = db.get(ProjectCredential, previous.id)
                stored.status, stored.revoked_at = "revoked", self.clock()
                self._update(current, "ready")

    def _confirm_revocation(self, job, key_id):
        if job.revoked_key_id is not None:
            if job.revoked_key_id != key_id:
                raise ProviderFailure(code="revocation_checkpoint_mismatch")
            return True
        trace = self.provider.revoke_key(job.target_space, key_id)
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is None:
                return False
            current.revoked_key_id = key_id
            current.provider_request_id = safe_request_id(trace) or current.provider_request_id
            return True
