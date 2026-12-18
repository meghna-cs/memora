from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .config import PROJECT_PATTERN, SPACE_PATTERN


def utc_now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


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
        CheckConstraint("condition IN ('off', 'on')"),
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
