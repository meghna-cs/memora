from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from time import perf_counter
from typing import Annotated, Literal
import logging

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from . import memory
from .feature_workflows import WorkflowInput, as_memory
from .config import PROJECT_PATTERN, Settings
from .geniffy import Geniffy, SECRET, redact, reject_sensitive
from .models import (
    Base, Benchmark, BenchmarkInput, Category, Correction, Cue, HandoffInput, MemoryInput, Project, ProjectInput,
    ProjectMetadata, Retrieval,
)

ProjectId = Annotated[str, Path(pattern=PROJECT_PATTERN)]
RecordId = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]
FactId = Annotated[int, Path(gt=0)]
WorkflowKind = Literal["architecture", "repo", "review", "incident"]
logger = logging.getLogger(__name__)


def create_app(settings=None, *, transport=None):
    settings = settings or Settings.load()
    kwargs = {"connect_args": {"check_same_thread": False}}
    if settings.database_url.endswith(":memory:"):
        kwargs["poolclass"] = StaticPool
    engine = create_engine(settings.database_url, **kwargs)
    client = Geniffy(settings.key.get_secret_value(), settings.space, transport)

    @asynccontextmanager
    async def lifespan(app):
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            if db.get(Project, "memora") is None:
                db.add(Project(id="memora", name="MEMORA", repository="", space=settings.space))
                db.commit()
        yield
        client.client.close()
        engine.dispose()

    app = FastAPI(title="MEMORA", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    app.add_middleware(
        CORSMiddleware, allow_origins=[settings.frontend_origin], allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.middleware("http")
    async def prevent_cross_origin_writes(request: Request, next_call):
        if request.method in {"POST", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin and origin not in {settings.frontend_origin, str(request.base_url).rstrip("/")}:
                return JSONResponse({"detail": "This origin cannot change MEMORA records."}, status_code=403)
        return await next_call(request)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, error):
        return JSONResponse(
            status_code=422, content={"detail": [
                {"field": redact(".".join(map(str, item["loc"]))), "message": redact(item["msg"])} for item in error.errors()
            ]},
        )

    def session():
        with Session(engine) as db:
            yield db

    def get_project(project_id: ProjectId, db: Session = Depends(session)):
        project = db.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project does not exist.")
        return project

    def scoped_project(project: Project = Depends(get_project)):
        if project.space != client.space:
            raise HTTPException(409, "No backend credential is configured for this project's space.")
        return project

    def connected_project(project: Project = Depends(scoped_project)):
        client.verify()
        return project

    def safe_recall(data: Cue, project: Project = Depends(scoped_project)):
        reject_sensitive(data.cue)
        client.verify()
        return data, project

    def measured(project, mode, operation):
        started = perf_counter()
        succeeded = False
        try:
            result = operation()
            succeeded = True
            return result
        finally:
            try:
                with Session(engine) as db:
                    db.add(Retrieval(project_id=project.id, mode=mode, succeeded=succeeded,
                                     milliseconds=round((perf_counter() - started) * 1000)))
                    db.commit()
            except SQLAlchemyError:
                logger.warning("Could not record MEMORA retrieval timing.")

    def project_info(project):
        return {
            "id": project.id, "name": project.name, "repository": project.repository, "space": project.space,
            "created_at": project.created_at,
            "credential_configured": project.space == client.space and client.configured,
        }

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/geniffy/status")
    def status():
        data = {"space": client.space, "key_configured": client.configured, "connected": False,
                "expires_at": settings.key_expires_on, "expiry_source": "operator" if settings.key_expires_on else None}
        try:
            identity = client.verify(refresh=True)
            client.request("GET", "/v1/sources", params={"limit": 1})
        except HTTPException as error:
            return {**data, "message": error.detail, "auth_failed": error.status_code in {401, 403}}
        expiry = identity.get("expires_at")
        if isinstance(expiry, str):
            try:
                parsed = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            except ValueError:
                pass
            else:
                data.update(expires_at=parsed.isoformat(), expiry_source="Geniffy")
        return {**data, "connected": True}

    @app.get("/api/projects")
    def projects(db: Session = Depends(session)):
        return [project_info(project) for project in db.scalars(select(Project).order_by(Project.created_at))]

    @app.post("/api/projects", status_code=201)
    def create_project(data: ProjectInput, db: Session = Depends(session)):
        if SECRET.search(data.model_dump_json()):
            raise HTTPException(422, "Remove credentials from project metadata.")
        project = Project(**data.model_dump())
        db.add(project)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "That project ID or Geniffy space is already registered.") from None
        return project_info(project)

    @app.get("/api/projects/{project_id}")
    def project(project: Project = Depends(get_project)):
        return project_info(project)

    @app.patch("/api/projects/{project_id}")
    def update_project(data: ProjectMetadata, project: Project = Depends(get_project), db: Session = Depends(session)):
        if SECRET.search(data.model_dump_json()):
            raise HTTPException(422, "Remove credentials from project metadata.")
        project.name = data.name
        project.repository = data.repository
        db.commit()
        return project_info(project)

    @app.get("/api/projects/{project_id}/memories")
    def records(
        project: Project = Depends(connected_project), category: Category | None = None,
        agent: str | None = Query(default=None, max_length=200),
        limit: int = Query(default=20, ge=1, le=30), cursor: int = Query(default=0, ge=0),
        view: Literal["full", "summary"] = "full",
    ):
        return memory.list_records(client, project, summary=view == "summary", kind=category, agent=agent, limit=limit, cursor=cursor)

    @app.post("/api/projects/{project_id}/memories", status_code=201)
    def submit_record(data: MemoryInput, response: Response, project: Project = Depends(connected_project)):
        result = memory.submit(client, project, data)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @app.get("/api/projects/{project_id}/memories/{memory_id}")
    def record(memory_id: RecordId, project: Project = Depends(connected_project)):
        return memory.detail(client, project, memory_id)

    @app.delete("/api/projects/{project_id}/memories/{memory_id}", status_code=204)
    def delete_record(memory_id: RecordId, project: Project = Depends(connected_project)):
        memory.delete_source(client, project, memory_id)

    @app.get("/api/projects/{project_id}/handoffs")
    def handoffs(project: Project = Depends(connected_project), cursor: int = Query(default=0, ge=0)):
        return memory.list_records(client, project, kind=Category.HANDOFF, cursor=cursor, limit=20)

    @app.post("/api/projects/{project_id}/handoffs", status_code=201)
    def submit_handoff(data: HandoffInput, response: Response, project: Project = Depends(connected_project)):
        result = memory.submit(client, project, data)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @app.patch("/api/projects/{project_id}/handoffs/{memory_id}")
    def update_handoff(memory_id: RecordId, data: HandoffInput, project: Project = Depends(connected_project)):
        previous = memory.detail(client, project, memory_id, fresh=True)
        if previous.get("type") != Category.HANDOFF:
            raise HTTPException(404, "No handoff exists with that identifier.")
        if previous.get("source_text_unavailable"):
            raise HTTPException(409, "Geniffy no longer returns the structured handoff. It can still be deleted.")
        handoff = data.model_copy(update={"source_agent": previous["source_agent"]})
        return memory.submit(client, project, handoff, previous=previous)

    @app.post("/api/projects/{project_id}/briefing")
    def briefing(recall=Depends(safe_recall)):
        data, project = recall
        return measured(project, "briefing", lambda: client.request("POST", "/v1/briefing", body={"cue": data.cue}))

    @app.post("/api/projects/{project_id}/search")
    def search(recall=Depends(safe_recall)):
        data, project = recall
        return measured(project, "search", lambda: client.request("POST", "/v1/search", body={"q": data.cue, "limit": 20}))

    @app.post("/api/projects/{project_id}/dead-ends")
    def dead_ends(recall=Depends(safe_recall)):
        data, project = recall

        def lookup():
            with ThreadPoolExecutor(max_workers=2) as pool:
                native = pool.submit(client.request, "POST", "/v1/skills/match", body={"text": data.cue})
                records = client.request("POST", "/v1/search", body={
                    "q": data.cue, "limit": 10, "labels": {memory.LABEL: Category.FAILED_APPROACH.value},
                })
                return {**native.result(), "memories": records.get("memories", [])}

        return measured(project, "dead ends", lookup)

    @app.post("/api/projects/{project_id}/context")
    def context(recall=Depends(safe_recall)):
        data, project = recall
        return measured(project, "context", lambda: client.request("POST", "/v1/context", body={"question": data.cue}))

    @app.get("/api/projects/{project_id}/workflows/{kind}")
    def workflow_records(kind: WorkflowKind, cursor: int = Query(default=0, ge=0),
                         project: Project = Depends(connected_project)):
        return memory.list_records(client, project, workflow=kind, cursor=cursor)

    @app.post("/api/projects/{project_id}/workflows", status_code=201)
    def submit_workflow(data: WorkflowInput, response: Response, project: Project = Depends(connected_project)):
        record, workflow = as_memory(data)
        result = memory.submit(client, project, record, workflow=workflow)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @app.post("/api/projects/{project_id}/workflows/{kind}/recall")
    def workflow_recall(kind: WorkflowKind, recall=Depends(safe_recall)):
        data, project = recall
        return measured(project, kind, lambda: client.request("POST", "/v1/context", body={
            "question": data.cue, "labels": {"memora_workflow": kind}, "with_sources": True,
        }))

    @app.get("/api/projects/{project_id}/facts")
    def facts(project: Project = Depends(connected_project), cursor: int = Query(default=0, ge=0)):
        return client.read("/v1/memories", params={"limit": 20, "cursor": cursor})

    @app.get("/api/projects/{project_id}/facts/{fact_id}")
    def fact(fact_id: FactId, project: Project = Depends(connected_project)):
        return client.read(f"/v1/memories/{fact_id}")

    @app.patch("/api/projects/{project_id}/facts/{fact_id}")
    def correct(fact_id: FactId, data: Correction, project: Project = Depends(connected_project)):
        if SECRET.search(data.text):
            raise HTTPException(422, "Remove credentials from the correction.")
        result = client.request("PATCH", f"/v1/memories/{fact_id}", body={"text": data.text})
        client.invalidate_memory(redact_sources=True)
        return result

    @app.delete("/api/projects/{project_id}/facts/{fact_id}", status_code=204)
    def forget(fact_id: FactId, project: Project = Depends(connected_project)):
        try:
            client.request("DELETE", f"/v1/memories/{fact_id}")
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        client.invalidate_memory(redact_sources=True)

    @app.get("/api/projects/{project_id}/review")
    def review(project: Project = Depends(connected_project)):
        return client.read("/v1/review", ttl=0)

    @app.get("/api/projects/{project_id}/review/decided")
    def reviewed_findings(project: Project = Depends(connected_project)):
        return client.read("/v1/findings", params={"status": "decided", "limit": 40}, ttl=0)

    @app.get("/api/projects/{project_id}/activity")
    def activity(project: Project = Depends(connected_project)):
        return client.read("/v1/sessions", params={"limit": 10}, ttl=20)

    @app.get("/api/projects/{project_id}/retrievals")
    def retrievals(project: Project = Depends(get_project), db: Session = Depends(session)):
        rows = db.scalars(select(Retrieval).where(Retrieval.project_id == project.id)
                          .order_by(Retrieval.id.desc()).limit(30)).all()
        elapsed = [row.milliseconds for row in rows if row.succeeded]
        return {"average_ms": round(sum(elapsed) / len(elapsed)) if elapsed else None,
                "sample_size": len(elapsed), "items": [
                    {"id": row.id, "mode": row.mode, "milliseconds": row.milliseconds, "succeeded": row.succeeded,
                     "created_at": row.created_at} for row in rows
                ]}

    @app.get("/api/projects/{project_id}/analytics")
    def analytics(project: Project = Depends(connected_project)):
        return {"categories": memory.category_counts(client, project), "source": "Geniffy structured sources"}

    @app.get("/api/projects/{project_id}/benchmarks")
    def benchmarks(project: Project = Depends(get_project), db: Session = Depends(session)):
        query = select(Benchmark).where(Benchmark.project_id == project.id).order_by(Benchmark.created_at.desc())
        return [{"measurement_source": "manual", **row.measurements, "id": row.id, "created_at": row.created_at}
                for row in db.scalars(query)]

    @app.post("/api/projects/{project_id}/benchmarks", status_code=201)
    def add_benchmark(data: BenchmarkInput, project: Project = Depends(get_project), db: Session = Depends(session)):
        if SECRET.search(data.model_dump_json()):
            raise HTTPException(422, "Remove credentials from benchmark measurements.")
        other = db.scalar(select(Benchmark).where(Benchmark.project_id == project.id, Benchmark.trial == data.trial))
        if other and other.measurements["task"] != data.task:
            raise HTTPException(409, "Both conditions of a trial must use the same task.")
        result = data.model_dump()
        row = Benchmark(project_id=project.id, trial=data.trial, condition=data.condition, measurements=result)
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            raise HTTPException(409, "This trial already has a measurement for that condition.") from None
        return dict(result, id=row.id, measurement_source="manual")

    return app


app = create_app()
