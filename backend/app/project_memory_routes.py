"""Engineering memory routes shared by the demo and hosted project scopes."""

from concurrent.futures import ThreadPoolExecutor
import logging
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from . import memory
from .feature_workflows import WorkflowInput, as_memory
from .geniffy import SECRET, reject_sensitive
from .models import (
    Benchmark, BenchmarkInput, Category, Correction, Cue, HandoffInput, MemoryInput,
    Retrieval, WorkspaceBenchmark, WorkspaceRetrieval,
)

RecordId = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]
FactId = Annotated[int, Path(gt=0)]
WorkflowKind = Literal["architecture", "repo", "review", "incident"]
RECALL_GROUPS = ("memories", "saved", "lessons", "episodes", "intentions")
logger = logging.getLogger(__name__)


def search_results(result):
    groups = {key: result[key] for key in RECALL_GROUPS if key in result}
    if "memories" not in groups or any(
        not isinstance(items, list) or not all(isinstance(hit, dict) for hit in items)
        for items in groups.values()
    ):
        raise HTTPException(502, "Geniffy did not return the expected search results.")
    return groups


def project_memory_routes(session, sessions, get_project, connected_project, *, prefix, hosted=False):
    router = APIRouter(prefix=prefix)
    benchmark_model = WorkspaceBenchmark if hosted else Benchmark
    retrieval_model = WorkspaceRetrieval if hosted else Retrieval

    def safe_recall(data: Cue, connection=Depends(connected_project)):
        reject_sensitive(data.cue)
        return data, connection()

    def measured(project, mode, operation):
        started = perf_counter()
        succeeded = False
        try:
            result = operation()
            succeeded = True
            return result
        finally:
            try:
                with sessions.begin() as db:
                    db.add(retrieval_model(project_id=project.id, mode=mode, succeeded=succeeded,
                                           milliseconds=round((perf_counter() - started) * 1000)))
            except SQLAlchemyError:
                logger.warning("Could not record MEMORA retrieval timing.")

    @router.get("/memories")
    def records(
        connection=Depends(connected_project), category: Category | None = None,
        agent: str | None = Query(default=None, max_length=200),
        limit: int = Query(default=20, ge=1, le=30), cursor: int = Query(default=0, ge=0),
        view: Literal["full", "summary"] | None = None,
    ):
        scope = connection()
        return memory.list_records(scope.client, scope.project, summary=view == "summary" or (view is None and hosted), kind=category,
                                   agent=agent, limit=limit, cursor=cursor)

    @router.post("/memories", status_code=201)
    def submit_record(data: MemoryInput, response: Response, connection=Depends(connected_project)):
        reject_sensitive(data.model_dump(mode="json"))
        scope = connection()
        result = memory.submit(scope.client, scope.project, data)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @router.get("/memories/{memory_id}")
    def record(memory_id: RecordId, connection=Depends(connected_project)):
        scope = connection()
        return memory.detail(scope.client, scope.project, memory_id)

    @router.patch("/memories/{memory_id}")
    def update_record(memory_id: RecordId, data: MemoryInput, connection=Depends(connected_project)):
        reject_sensitive(data.model_dump(mode="json"))
        scope = connection()
        return memory.update_record(scope.client, scope.project, memory_id, data)

    @router.delete("/memories/{memory_id}", status_code=204)
    def delete_record(memory_id: RecordId, connection=Depends(connected_project)):
        scope = connection()
        memory.delete_source(scope.client, scope.project, memory_id)

    @router.get("/handoffs")
    def handoffs(connection=Depends(connected_project), cursor: int = Query(default=0, ge=0)):
        scope = connection()
        return memory.list_records(scope.client, scope.project, kind=Category.HANDOFF, cursor=cursor, limit=20)

    @router.post("/handoffs", status_code=201)
    def submit_handoff(data: HandoffInput, response: Response, connection=Depends(connected_project)):
        reject_sensitive(data.model_dump(mode="json"))
        scope = connection()
        result = memory.submit(scope.client, scope.project, data)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @router.patch("/handoffs/{memory_id}")
    def update_handoff(memory_id: RecordId, data: HandoffInput, connection=Depends(connected_project)):
        reject_sensitive(data.model_dump(mode="json"))
        scope = connection()
        previous = memory.detail(scope.client, scope.project, memory_id, fresh=True)
        if previous.get("type") != Category.HANDOFF:
            raise HTTPException(404, "No handoff exists with that identifier.")
        if previous.get("source_text_unavailable"):
            raise HTTPException(409, "Geniffy no longer returns the structured handoff. It can still be deleted.")
        handoff = data.model_copy(update={"source_agent": previous["source_agent"]})
        return memory.submit(scope.client, scope.project, handoff, previous=previous)

    @router.post("/briefing")
    def briefing(recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, "briefing", lambda: client.request("POST", "/v1/briefing", body={"cue": data.cue}))

    @router.post("/search")
    def search(recall=Depends(safe_recall)):
        data, (project, client) = recall
        def lookup():
            result = client.request("POST", "/v1/search", body={"q": data.cue, "limit": 20})
            return search_results(result) if hosted else result

        return measured(project, "search", lookup)

    @router.post("/dead-ends")
    def dead_ends(recall=Depends(safe_recall)):
        data, (project, client) = recall

        def lookup():
            with ThreadPoolExecutor(max_workers=2) as pool:
                native = pool.submit(client.request, "POST", "/v1/skills/match", body={"text": data.cue})
                records = client.request("POST", "/v1/search", body={
                    "q": data.cue, "limit": 10, "labels": {memory.LABEL: Category.FAILED_APPROACH.value},
                })
                return {**native.result(), **search_results(records)}

        return measured(project, "dead ends", lookup)

    @router.post("/context")
    def context(recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, "context", lambda: client.request("POST", "/v1/context", body={"question": data.cue}))

    @router.get("/workflows/{kind}")
    def workflow_records(kind: WorkflowKind, cursor: int = Query(default=0, ge=0),
                         connection=Depends(connected_project)):
        scope = connection()
        return memory.list_records(scope.client, scope.project, workflow=kind, cursor=cursor)

    @router.post("/workflows", status_code=201)
    def submit_workflow(data: WorkflowInput, response: Response, connection=Depends(connected_project)):
        reject_sensitive(data.model_dump(mode="json"))
        scope = connection()
        record, workflow = as_memory(data)
        result = memory.submit(scope.client, scope.project, record, workflow=workflow)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @router.post("/workflows/{kind}/recall")
    def workflow_recall(kind: WorkflowKind, recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, kind, lambda: client.request("POST", "/v1/context", body={
            "question": data.cue, "labels": {"memora_workflow": kind}, "with_sources": True,
        }))

    @router.get("/facts")
    def facts(connection=Depends(connected_project), cursor: int = Query(default=0, ge=0)):
        scope = connection()
        return scope.client.read("/v1/memories", params={"limit": 20, "cursor": cursor})

    @router.get("/facts/{fact_id}")
    def fact(fact_id: FactId, connection=Depends(connected_project)):
        scope = connection()
        return scope.client.read(f"/v1/memories/{fact_id}")

    @router.patch("/facts/{fact_id}")
    def correct(fact_id: FactId, data: Correction, connection=Depends(connected_project)):
        reject_sensitive(data.text)
        scope = connection()
        result = scope.client.request("PATCH", f"/v1/memories/{fact_id}", body={"text": data.text})
        scope.client.invalidate_memory(redact_sources=True)
        return result

    @router.delete("/facts/{fact_id}", status_code=204)
    def forget(fact_id: FactId, connection=Depends(connected_project)):
        scope = connection()
        try:
            scope.client.request("DELETE", f"/v1/memories/{fact_id}")
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        scope.client.invalidate_memory(redact_sources=True)

    @router.get("/review")
    def review(connection=Depends(connected_project)):
        scope = connection()
        return scope.client.read("/v1/review", ttl=0)

    @router.get("/review/decided")
    def reviewed_findings(connection=Depends(connected_project)):
        scope = connection()
        return scope.client.read("/v1/findings", params={"status": "decided", "limit": 40}, ttl=0)

    if hosted:
        @router.get("/review/findings")
        def open_findings(connection=Depends(connected_project)):
            scope = connection()
            return scope.client.read("/v1/findings", params={"status": "open", "limit": 40}, ttl=0)

    @router.get("/activity")
    def activity(connection=Depends(connected_project)):
        scope = connection()
        return scope.client.read("/v1/sessions", params={"limit": 10}, ttl=20)

    @router.get("/retrievals")
    def retrievals(project=Depends(get_project), db: Session = Depends(session)):
        rows = db.scalars(select(retrieval_model).where(retrieval_model.project_id == project.id)
                          .order_by(retrieval_model.created_at.desc(), retrieval_model.id.desc()).limit(30)).all()
        elapsed = [row.milliseconds for row in rows if row.succeeded]
        return {"average_ms": round(sum(elapsed) / len(elapsed)) if elapsed else None,
                "sample_size": len(elapsed), "items": [
                    {"id": row.id, "mode": row.mode, "milliseconds": row.milliseconds, "succeeded": row.succeeded,
                     "created_at": row.created_at} for row in rows
                ]}

    @router.get("/analytics")
    def analytics(connection=Depends(connected_project)):
        scope = connection()
        return {"categories": memory.category_counts(scope.client, scope.project), "source": "Geniffy structured sources"}

    @router.get("/benchmarks")
    def benchmarks(project=Depends(get_project), db: Session = Depends(session)):
        query = select(benchmark_model).where(benchmark_model.project_id == project.id).order_by(benchmark_model.created_at.desc())
        return [{"measurement_source": "manual", **row.measurements, "id": row.id, "created_at": row.created_at}
                for row in db.scalars(query)]

    @router.post("/benchmarks", status_code=201)
    def add_benchmark(data: BenchmarkInput, project=Depends(get_project), db: Session = Depends(session)):
        if SECRET.search(data.model_dump_json()):
            raise HTTPException(422, "Remove credentials from benchmark measurements.")
        other = db.scalar(select(benchmark_model).where(benchmark_model.project_id == project.id, benchmark_model.trial == data.trial))
        if other and other.measurements["task"] != data.task:
            raise HTTPException(409, "Both conditions of a trial must use the same task.")
        result = data.model_dump()
        row = benchmark_model(project_id=project.id, trial=data.trial, condition=data.condition, measurements=result)
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            raise HTTPException(409, "This trial already has a measurement for that condition.") from None
        return dict(result, id=row.id, measurement_source="manual")

    return router
