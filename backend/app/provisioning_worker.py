from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.orm import sessionmaker

from .geniffy import safe_request_id
from .models import ProjectCredential, ProvisioningJob, as_utc, utc_now
from .project_provisioning import ProviderFailure, ProvisioningProvider
from .provider_secrets import SecretStore, SecretStoreError


def sqlite_writer(db):
    connection = db.connection()
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")


class ProvisioningWorker:
    """Process one durable step at a time. No live provider is registered by the app."""

    def __init__(self, engine, provider: ProvisioningProvider, secrets: SecretStore, *,
                 clock: Callable[[], datetime] = utc_now, lease=timedelta(minutes=2), max_failures=5,
                 default_key_lifetime: timedelta | None = None):
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.provider = provider
        self.secrets = secrets
        self.clock = clock
        self.lease = lease
        self.max_failures = max_failures
        self.default_key_lifetime = default_key_lifetime

    def run_once(self, *, job_id=None) -> bool:
        job, phase = self._claim(job_id)
        if job is None:
            return False
        try:
            if phase == "materialize":
                trace = self.provider.materialize_space(job.target_space, external_id=f"memora-bootstrap-{job.project_id}")
                self._finish(job, "queued", phase="issue", request_id=trace)
            elif phase == "issue":
                self._issue(job)
            elif phase == "reconcile":
                self._reconcile(job)
            elif phase == "verify":
                self._verify(job)
            elif phase == "retire":
                self._retire(job)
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

    def _claim(self, job_id):
        with self.sessions.begin() as db:
            sqlite_writer(db)
            now = self.clock()
            query = select(ProvisioningJob).where(
                ProvisioningJob.status.in_(("queued", "running", "verifying", "retryable_failure")),
                ProvisioningJob.available_at <= now,
                or_(ProvisioningJob.lease_until.is_(None), ProvisioningJob.lease_until <= now),
            )
            if job_id is not None:
                query = query.where(ProvisioningJob.id == job_id)
            job = db.scalar(query.order_by(ProvisioningJob.available_at, ProvisioningJob.created_at, ProvisioningJob.id)
                            .limit(1).with_for_update(skip_locked=True))
            if job is None:
                return None, None
            phase = job.phase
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

    @staticmethod
    def _reference(job):
        return f"project-key/{job.attempt_id}"

    def _issue(self, job):
        if job.requested_expiry is not None and as_utc(job.requested_expiry) <= self.clock():
            raise ProviderFailure(issuance_rejected=True, code="requested_expiry_passed")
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
                self.secrets.put(reference, response.secret)
            except SecretStoreError:
                # The key already exists remotely. The response ID helps reconcile it.
                raise ProviderFailure(request_id=response.request_id) from None
            db.add(ProjectCredential(id=job.attempt_id, project_id=job.project_id, provider="geniffy",
                                     space=job.target_space, provider_key_id=key.id, secret_ref=reference,
                                     version=version + 1, requested_expiry=job.requested_expiry,
                                     confirmed_expiry=key.expires_at, status="candidate"))
            self._update(current, "verifying", phase="verify", request_id=response.request_id)

    def _reconcile(self, job):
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
        with self.sessions() as db:
            candidate = db.get(ProjectCredential, job.attempt_id)
        if candidate and (candidate.status != "candidate" or candidate.provider_key_id != key_id):
            self._finish(job, "operator_review", code="orphan_mismatch",
                         message="Key metadata did not match the stored credential.")
            return
        if not self._confirm_revocation(job, key_id):
            return
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is not None:
                self.secrets.delete(self._reference(job))
                if candidate is not None:
                    stored = db.get(ProjectCredential, job.attempt_id)
                    stored.status, stored.revoked_at = "revoked", self.clock()
                count = job.attempt_number
                status = "retryable_failure" if count < self.max_failures else "operator_review"
                self._update(current, status, phase="issue", code="orphan_revoked",
                             message="The orphaned key was revoked.", retry_count=count)

    def _verify(self, job):
        with self.sessions() as db:
            candidate = db.get(ProjectCredential, job.attempt_id)
        secret = self.secrets.get(candidate.secret_ref) if candidate and candidate.status == "candidate" else None
        if secret is None:
            self._finish(job, "queued", phase="reconcile", code="candidate_secret_missing",
                         message="The credential secret is unavailable.")
            return
        confirmed = candidate.confirmed_expiry
        requested = candidate.requested_expiry
        if ((requested is not None and as_utc(requested) <= self.clock())
                or (confirmed is not None and (as_utc(confirmed) <= self.clock()
                                               or requested and as_utc(confirmed) != as_utc(requested)))):
            self._finish(job, "operator_review", code="expiry_mismatch",
                         message="The provider returned an expired or mismatched credential.")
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
        if not self._confirm_revocation(job, previous.provider_key_id):
            return
        with self.sessions.begin() as db:
            current = self._owned(db, job)
            if current is not None:
                self.secrets.delete(previous.secret_ref)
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
