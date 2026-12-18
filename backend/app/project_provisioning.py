from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import select, text

from .models import ACTIVE_PROVISIONING, ProjectCredential, ProvisioningJob, WorkspaceProject


@dataclass(frozen=True)
class ProjectSpaceReservation:
    space: str
    status: Literal["pending_provisioning"] = "pending_provisioning"


class ProjectProvisioner(Protocol):
    def reserve(self, project_id: UUID) -> ProjectSpaceReservation: ...


class PendingGeniffyProvisioner:
    """Reserve a MEMORA-owned target without authorizing access to a provider space."""

    def reserve(self, project_id: UUID) -> ProjectSpaceReservation:
        return ProjectSpaceReservation(space=f"memora-wp-{project_id.hex}")


@dataclass(frozen=True)
class KeyMetadata:
    id: int
    space: str
    name: str
    expires_at: datetime | None = None


@dataclass(frozen=True)
class IssuedKey:
    metadata: KeyMetadata
    secret: SecretStr
    request_id: str | None = None


class ProvisioningProvider(Protocol):
    def materialize_space(self, space: str, *, external_id: str) -> str | None: ...
    def issue_key(self, space: str, *, name: str, expires_at: datetime | None) -> IssuedKey: ...
    def list_keys(self, space: str) -> list[KeyMetadata]: ...
    def verify_scope(self, space: str, secret: SecretStr) -> bool: ...
    def check_health(self, space: str, secret: SecretStr) -> bool: ...
    def revoke_key(self, space: str, key_id: int) -> str | None: ...


class ProviderFailure(Exception):
    """The client may mark issuance rejected only when it knows no key was created."""

    def __init__(self, *, retryable=False, issuance_rejected=False, request_id=None, code=None):
        super().__init__("The provider operation failed.")
        self.retryable = retryable
        self.issuance_rejected = issuance_rejected
        self.request_id = request_id
        self.code = code if code in {
            "secret_store_failed", "requested_expiry_passed", "revocation_checkpoint_mismatch",
        } else None


def enqueue_provisioning(db, project_id, *, expires_at=None, rotate=False) -> ProvisioningJob:
    if expires_at is not None and expires_at.utcoffset() is None:
        raise ValueError("Credential expiry must include a time zone.")
    # The row lock serializes PostgreSQL callers. The unique index also protects
    # against concurrent inserts, including SQLite callers outside the API.
    project = db.scalar(select(WorkspaceProject).where(WorkspaceProject.id == str(project_id)).with_for_update())
    if project is None or project.archived_at is not None:
        raise ValueError("An active workspace project is required.")
    job = db.scalar(select(ProvisioningJob).where(ProvisioningJob.project_id == project.id, text(ACTIVE_PROVISIONING)))
    if job is not None:
        return job
    active = db.scalar(select(ProjectCredential.id).where(
        ProjectCredential.project_id == project.id, ProjectCredential.status == "active",
    ))
    if bool(active) != rotate:
        raise ValueError("Rotation requires an active credential. Initial provisioning requires an unconfigured project.")
    job = ProvisioningJob(id=str(uuid4()), project_id=project.id, target_space=project.provider_space,
                          requested_expiry=expires_at, phase="issue" if rotate else "materialize")
    db.add(job)
    db.flush()
    return job


def enqueue_rotation(db, project_id, *, expires_at=None) -> ProvisioningJob:
    return enqueue_provisioning(db, project_id, expires_at=expires_at, rotate=True)
