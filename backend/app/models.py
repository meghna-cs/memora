from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import (
    JSON, BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, LargeBinary, MetaData, String,
    UniqueConstraint, Uuid, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .config import PROJECT_PATTERN, SPACE_PATTERN


def utc_now():
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })


class Project(Base):
    __tablename__ = "project"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str]
    repository: Mapped[str]
    space: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class Benchmark(Base):
    __tablename__ = "benchmark"
    __table_args__ = (
        UniqueConstraint("project_id", "trial", "condition"),
        CheckConstraint("condition IN ('off', 'on')", name="condition_allowed"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("project.id"))
    trial: Mapped[str]
    condition: Mapped[str]
    measurements: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class Retrieval(Base):
    __tablename__ = "retrieval"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("project.id"), index=True)
    mode: Mapped[str]
    milliseconds: Mapped[int]
    succeeded: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class User(Base):
    __tablename__ = "app_user"
    __table_args__ = (CheckConstraint("status IN ('active', 'disabled')", name="status_allowed"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class UserSession(Base):
    __tablename__ = "user_session"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class WorkspaceRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class Workspace(Base):
    __tablename__ = "workspace"

    # The owner membership must exist at commit. Deferral lets both rows be created together.
    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey(
        "workspace_membership.owner_workspace_id", deferrable=True, initially="DEFERRED", use_alter=True,
    ), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(81), unique=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class WorkspaceMembership(Base):
    __tablename__ = "workspace_membership"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id"),
        CheckConstraint("role IN ('owner', 'admin', 'member')", name="role_allowed"),
        CheckConstraint("(role = 'owner' AND owner_workspace_id IS NOT NULL AND owner_workspace_id = workspace_id) "
                        "OR (role <> 'owner' AND owner_workspace_id IS NULL)", name="owner_workspace"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspace.id"))
    user_id: Mapped[str] = mapped_column(ForeignKey("app_user.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    # The unique, nullable key marks the only owner row and permits other memberships.
    owner_workspace_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), unique=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceInvitation(Base):
    __tablename__ = "workspace_invitation"
    __table_args__ = (
        CheckConstraint("invited_role IN ('admin', 'member')", name="role_allowed"),
        CheckConstraint("status IN ('pending', 'accepted', 'declined', 'revoked', 'expired')", name="status_allowed"),
        Index("ix_workspace_invitation_workspace_status", "workspace_id", "status"),
        Index("uq_workspace_invitation_pending_email", "workspace_id", "invited_email", unique=True,
              sqlite_where=text("status = 'pending'"), postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspace.id"))
    invited_email: Mapped[str] = mapped_column(String(254))
    invited_user_id: Mapped[str | None] = mapped_column(ForeignKey("app_user.id"))
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    invited_role: Mapped[str] = mapped_column(String(16))
    invited_by: Mapped[str] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="pending")


class WorkspaceProject(Base):
    __tablename__ = "workspace_project"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug"),
        Index("ix_workspace_project_workspace_archived", "workspace_id", "archived_at"),
        Index("uq_workspace_project_provider_binding", "id", "provider_space", unique=True),
        CheckConstraint("provider_space LIKE 'memora-wp-%' AND length(provider_space) = 42", name="provider_namespace"),
        CheckConstraint("provider_status = 'pending_provisioning'", name="provider_status"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspace.id"))
    name: Mapped[str] = mapped_column(String(200))
    repository_url: Mapped[str | None] = mapped_column(String(2083))
    slug: Mapped[str] = mapped_column(String(81))
    created_by: Mapped[str] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_space: Mapped[str] = mapped_column(String(42), unique=True)
    provider_status: Mapped[str] = mapped_column(String(32))
    provider_account_binding: Mapped[str | None] = mapped_column(Uuid(as_uuid=False))


ACTIVE_PROVISIONING = "status IN ('queued', 'running', 'verifying', 'retryable_failure', 'operator_review')"


class WorkspaceProjectGrant(Base):
    __tablename__ = "workspace_project_grant"

    project_id: Mapped[str] = mapped_column(ForeignKey("workspace_project.id", ondelete="CASCADE"), primary_key=True)
    membership_id: Mapped[str] = mapped_column(
        ForeignKey("workspace_membership.id", ondelete="CASCADE"), primary_key=True, index=True)


class WorkspaceBenchmark(Base):
    __tablename__ = "workspace_benchmark"
    __table_args__ = (
        UniqueConstraint("project_id", "trial", "condition"),
        CheckConstraint("condition IN ('off', 'on')", name="condition_allowed"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("workspace_project.id", ondelete="CASCADE"))
    trial: Mapped[str]
    condition: Mapped[str]
    measurements: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceRetrieval(Base):
    __tablename__ = "workspace_retrieval"
    __table_args__ = (Index("ix_workspace_retrieval_project_created", "project_id", "created_at"),)

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("workspace_project.id", ondelete="CASCADE"))
    mode: Mapped[str]
    milliseconds: Mapped[int]
    succeeded: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ProvisioningJob(Base):
    __tablename__ = "provisioning_job"
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "target_space"], ["workspace_project.id", "workspace_project.provider_space"]),
        CheckConstraint("status IN ('queued', 'running', 'verifying', 'ready', 'retryable_failure', "
                        "'operator_review', 'permanently_failed')", name="status_allowed"),
        CheckConstraint("phase IN ('materialize', 'issue', 'reconcile', 'verify', 'retire')", name="phase_allowed"),
        Index("uq_provisioning_job_active_project", "project_id", unique=True,
              sqlite_where=text(ACTIVE_PROVISIONING), postgresql_where=text(ACTIVE_PROVISIONING)),
        Index("ix_provisioning_job_queue", "status", "available_at", "lease_until"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    project_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), index=True)
    target_space: Mapped[str] = mapped_column(String(42))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    phase: Mapped[str] = mapped_column(String(16), default="materialize")
    attempt_number: Mapped[int] = mapped_column(default=0)
    attempt_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), unique=True)
    provider_key_name: Mapped[str | None] = mapped_column(String(100), unique=True)
    secret_backend: Mapped[str | None] = mapped_column(String(20))
    last_error_code: Mapped[str | None] = mapped_column(String(32))
    last_error_message: Mapped[str | None] = mapped_column(String(200))
    provider_request_id: Mapped[str | None] = mapped_column(String(100))
    revoked_key_id: Mapped[int | None] = mapped_column(BigInteger)
    requested_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    lease_token: Mapped[str | None] = mapped_column(Uuid(as_uuid=False))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(default=0)


class ProjectCredential(Base):
    __tablename__ = "project_credential"
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "space"], ["workspace_project.id", "workspace_project.provider_space"]),
        UniqueConstraint("project_id", "version"),
        UniqueConstraint("provider", "space", "provider_key_id"),
        CheckConstraint("status IN ('candidate', 'active', 'retiring', 'revoked')", name="status_allowed"),
        Index("uq_project_credential_active_project", "project_id", unique=True,
              sqlite_where=text("status = 'active'"), postgresql_where=text("status = 'active'")),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    project_id: Mapped[str] = mapped_column(Uuid(as_uuid=False))
    provider: Mapped[str] = mapped_column(String(24))
    space: Mapped[str] = mapped_column(String(42))
    provider_key_id: Mapped[int] = mapped_column(BigInteger)
    secret_ref: Mapped[str] = mapped_column(String(100), unique=True)
    version: Mapped[int]
    requested_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProjectSecret(Base):
    __tablename__ = "project_secret"

    reference: Mapped[str] = mapped_column(String(48), primary_key=True)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)


class ProjectMcpToken(Base):
    __tablename__ = "project_mcp_token"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    session_digest: Mapped[str] = mapped_column(ForeignKey("user_session.token_hash", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("workspace_project.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent: Mapped[str | None] = mapped_column(String(16))
    tool_count: Mapped[int | None]
    last_operation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Item = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Items = Annotated[list[Item], Field(max_length=12)]
SourceId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]


class ProjectInput(Input):
    id: str = Field(pattern=PROJECT_PATTERN)
    name: Short
    repository: str = Field(default="", max_length=500)
    space: str = Field(pattern=SPACE_PATTERN)


class ProjectMetadata(Input):
    name: Short
    repository: str = Field(default="", max_length=500)


class Category(StrEnum):
    DECISION = "DECISION"
    FAILED_APPROACH = "FAILED_APPROACH"
    VERIFIED_FIX = "VERIFIED_FIX"
    BUG = "BUG"
    ARCHITECTURE = "ARCHITECTURE"
    CONVENTION = "CONVENTION"
    HANDOFF = "HANDOFF"
    INCIDENT = "INCIDENT"
    REVIEW_FEEDBACK = "REVIEW_FEEDBACK"
    PROJECT_CONTEXT = "PROJECT_CONTEXT"


class MemoryInput(Input):
    type: Category
    title: Short
    summary: str = Field(min_length=1, max_length=1200)
    details: str = Field(default="", max_length=4000)
    evidence: str = Field(default="", max_length=2000)
    source_agent: Short
    source_session: str = Field(default="", max_length=200)
    source_reference: str = Field(default="", max_length=500)
    confidence: float | None = Field(default=None, ge=0, le=1)
    related_memories: list[SourceId] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def require_evidence(self):
        if self.type in {Category.VERIFIED_FIX, Category.FAILED_APPROACH} and not self.evidence:
            raise ValueError("Verified fixes and failed approaches require evidence.")
        if self.type is Category.HANDOFF:
            raise ValueError("Submit a handoff using the structured handoff form.")
        return self


class Attempt(Input):
    approach: Item
    reason: Item


class HandoffInput(Input):
    task: Short
    completed: Items = Field(default_factory=list)
    failed_attempts: list[Attempt] = Field(default_factory=list, max_length=12)
    verified_findings: Items = Field(default_factory=list)
    files_modified: Items = Field(default_factory=list)
    blockers: Items = Field(default_factory=list)
    next_steps: Items = Field(default_factory=list)
    source_agent: Short
    receiving_agent: str = Field(default="", max_length=200)
    status: Literal["handoff_pending", "in_progress", "completed"] = "handoff_pending"
    related_memories: list[SourceId] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def require_next_step(self):
        if self.status != "completed" and not self.next_steps:
            raise ValueError("An unfinished handoff needs at least one next step.")
        return self


class Cue(Input):
    cue: str = Field(min_length=1, max_length=2000)


class Correction(Input):
    text: str = Field(min_length=1, max_length=2000)


class BenchmarkInput(Input):
    trial: Short
    task: Short
    condition: Literal["off", "on"]
    seconds: float = Field(gt=0, le=86400)
    repeated_failures: int = Field(ge=0, le=10000)
    attempts: int = Field(ge=0, le=10000)
    tool_calls: int | None = Field(default=None, ge=0, le=100000)
    completed: bool
    notes: str = Field(default="", max_length=1200)

class AgentConnection(Base):
    __tablename__ = "agent_connection"
    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    token_digest: Mapped[str] = mapped_column(String(64))
    agent: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tool_count: Mapped[int | None]
    last_operation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentProjectGrant(Base):
    __tablename__ = "agent_project_grant"
    connection_id: Mapped[str] = mapped_column(ForeignKey("agent_connection.id", ondelete="CASCADE"), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("workspace_project.id", ondelete="CASCADE"), primary_key=True)
    membership_id: Mapped[str] = mapped_column(ForeignKey("workspace_membership.id", ondelete="CASCADE"), index=True)
