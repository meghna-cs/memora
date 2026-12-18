from typing import Annotated, Literal

from pydantic import Field

from .models import Category, Input, Item, Items, MemoryInput, Short, SourceId


CATEGORIES = {
    "architecture": Category.ARCHITECTURE,
    "repo": Category.PROJECT_CONTEXT,
    "review": Category.REVIEW_FEEDBACK,
    "incident": Category.INCIDENT,
}


class WorkflowBase(Input):
    title: Short
    source_agent: Short
    source_reference: Item
    evidence: Item
    related_memories: list[SourceId] = Field(default_factory=list, max_length=12)


class Architecture(WorkflowBase):
    workflow: Literal["architecture"]
    decision: Item
    context: Item
    alternatives: Annotated[Items, Field(min_length=1)]
    tradeoffs: Item
    consequences: Item
    state: Literal["proposed", "accepted", "superseded"]


class RepositoryGuide(WorkflowBase):
    workflow: Literal["repo"]
    component: Short
    entry_point: Item
    purpose: Item
    procedure: Annotated[Items, Field(min_length=1)]
    verification: Item
    owner: Short


class ReviewPattern(WorkflowBase):
    workflow: Literal["review"]
    finding: Item
    trigger: Item
    expected_change: Item
    verification: Item
    severity: Literal["advisory", "major", "blocking"]


class Incident(WorkflowBase):
    workflow: Literal["incident"]
    symptom: Item
    component: Short
    root_cause: Item
    resolution: Item
    verification: Item
    prevention: Item
    state: Literal["investigating", "mitigated", "resolved"]


WorkflowInput = Annotated[Architecture | RepositoryGuide | ReviewPattern | Incident, Field(discriminator="workflow")]

SUMMARIES = {"architecture": "decision", "repo": "purpose", "review": "finding", "incident": "symptom"}


def as_memory(data):
    fields = data.model_dump(exclude=set(WorkflowBase.model_fields) | {"workflow"})
    details = "\n".join(
        f"{key.replace('_', ' ').capitalize()}: {', '.join(value) if isinstance(value, list) else value}"
        for key, value in fields.items()
    )
    return MemoryInput(
        **data.model_dump(include=set(WorkflowBase.model_fields)), type=CATEGORIES[data.workflow],
        summary=fields[SUMMARIES[data.workflow]], details=details[:4000],
    ), {"kind": data.workflow, "fields": fields}
