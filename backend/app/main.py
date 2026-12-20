from contextlib import asynccontextmanager
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from time import perf_counter
from typing import Annotated, Literal
from urllib.parse import urlsplit
import logging
import os

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from . import memory
from .auth import Authentication
from .feature_workflows import WorkflowInput, as_memory
from .config import PROJECT_PATTERN, Settings
from .database import DatabaseSchemaError, create_database_engine, initialize_database, log_database_failure
from .encrypted_secrets import EncryptedProjectSecrets
from .geniffy import Geniffy, SECRET, redact, reject_sensitive
from .models import (
    Benchmark, BenchmarkInput, Category, Correction, Cue, HandoffInput, MemoryInput, Project, ProjectInput,
    ProjectMetadata, Retrieval,
)
from .providers import HackathonProviders, ProjectMemory, ProjectProviders, WorkspaceProviders
from .provider_secrets import HostedProjectSecrets, RenderProjectSecrets
from .project_provisioning import PendingGeniffyProvisioner
from .project_mcp import project_mcp_router
from .vault_secrets import VaultProjectSecrets
from .workspace_projects import workspace_project_router
from .workspace_memory import workspace_memory_router
from .workspaces import workspace_router
from .workspace_members import workspace_members_router
from .web import WebBuild
from .invitation_delivery import InvitationDelivery

ProjectId = Annotated[str, Path(pattern=PROJECT_PATTERN)]
RecordId = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]
FactId = Annotated[int, Path(gt=0)]
WorkflowKind = Literal["architecture", "repo", "review", "incident"]
logger = logging.getLogger(__name__)
READINESS_TIMEOUT_SECONDS = 3.0


def create_app(settings=None, *, transport=None, providers: ProjectProviders | None = None, invitation_transport=None):
    if os.environ.get("MEMORA_GENIFFY_OPERATOR_KEY") or os.environ.get("MEMORA_VAULT_WORKER_TOKEN"):
        raise RuntimeError("Worker provisioning credentials must be removed from the API process environment.")
    settings = settings or Settings.load()
    web = WebBuild(settings.web_dist) if settings.web_dist is not None else None
    engine = create_database_engine(settings.database_url)
    auth = Authentication(engine, settings)
    hackathon = HackathonProviders(settings.hackathon_project_keys, transport=transport) if settings.hackathon_demo else None
    hosted_memory = bool(settings.workspace_memory_store)
    project_secrets = RenderProjectSecrets()
    if settings.workspace_memory_store == "vault":
        project_secrets = HostedProjectSecrets(VaultProjectSecrets(
            settings.vault_address, settings.vault_mount, "production", settings.vault_runtime_token,
        ))
    elif settings.workspace_memory_store == "postgres-encrypted":
        managed = EncryptedProjectSecrets(engine, settings.project_store_key)
        legacy = None
        if settings.vault_runtime_token.get_secret_value():
            legacy = VaultProjectSecrets(settings.vault_address, settings.vault_mount, "production",
                                         settings.vault_runtime_token)
        project_secrets = HostedProjectSecrets(managed, legacy=legacy)
    workspace_providers = WorkspaceProviders(project_secrets, transport=transport) if hosted_memory else hackathon
    project_mcp = bool(settings.mcp_signing_key.get_secret_value())
    delivery = (InvitationDelivery(settings.invitation_from, settings.resend_api_key, transport=invitation_transport)
                if settings.invitation_from else None)
    demo = settings.profile == "demo"
    if providers is None:
        if demo:
            client = Geniffy(settings.key.get_secret_value(), settings.space, transport)
            providers = ProjectProviders(client, diagnostic=client)
        else:
            providers = ProjectProviders()

    @asynccontextmanager
    async def lifespan(app):
        try:
            try:
                initialize_database(engine, demo_space=settings.space if demo else None,
                                    bootstrap=isinstance(engine.pool, StaticPool),
                                    require_revision=web is not None or settings.hackathon_demo)
            except (SQLAlchemyError, DatabaseSchemaError):
                if web is None:
                    raise
                raise RuntimeError("The hosted MEMORA database is unavailable during startup.") from None
            yield
        finally:
            if delivery is not None:
                delivery.close()
            providers.close()
            if workspace_providers is not None:
                workspace_providers.close()
            if isinstance(project_secrets, HostedProjectSecrets):
                project_secrets.close()
            engine.dispose()

    app = FastAPI(title="MEMORA", lifespan=lifespan, docs_url=None if web else "/docs",
                  redoc_url=None if web else "/redoc", openapi_url=None if web else "/openapi.json")
    protected = APIRouter(dependencies=[Depends(auth.require_demo_owner)])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver",
                                                           urlsplit(settings.frontend_origin).hostname])
    app.add_middleware(
        CORSMiddleware, allow_origins=[settings.frontend_origin], allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type"], allow_credentials=True, expose_headers=["X-MEMORA-Session"],
    )

    @app.middleware("http")
    async def prevent_cross_origin_writes(request: Request, next_call):
        api_request = request.url.path.startswith("/api/")
        native_mcp = project_mcp and request.method == "POST" and request.url.path.startswith("/api/mcp/")
        if (api_request and request.method not in {"GET", "HEAD", "OPTIONS"}
                and request.headers.get("origin") != settings.frontend_origin
                and not (native_mcp and "origin" not in request.headers)):
            return JSONResponse({"detail": "This origin cannot change MEMORA records."}, status_code=403,
                                headers={"Cache-Control": "no-store"})
        response = await next_call(request)
        if web is not None and request.method == "GET" and request.url.path == "/api/ready" and response.status_code == 400:
            logger.warning("event=readiness_failure stage=middleware category=host_rejected status=400")
        if api_request:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        if request.url.path.startswith("/api/auth/"):
            return JSONResponse({"detail": "Enter a valid email and password. New passwords need 12–128 characters."},
                                status_code=422)
        if request.url.path.startswith("/api/invitations/"):
            return JSONResponse({"detail": "Invalid invitation response."}, status_code=422)
        return JSONResponse(
            status_code=422, content={"detail": [
                {"field": redact(".".join(map(str, item["loc"]))), "message": redact(item["msg"])} for item in error.errors()
            ]},
        )

    if web is not None:
        @app.exception_handler(SQLAlchemyError)
        async def database_error(request, error):
            route = request.scope.get("route")
            log_database_failure(error, phase="request", stage="database_operation",
                                 route=route.name if isinstance(route, APIRoute) else None)
            return JSONResponse({"detail": "MEMORA database unavailable."}, status_code=503,
                                headers={"Cache-Control": "no-store"})

    def session():
        with Session(engine) as db:
            yield db

    def get_project(project_id: ProjectId, db: Session = Depends(session)):
        project = db.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project does not exist.")
        return project

    def scoped_project(project: Project = Depends(get_project)) -> ProjectMemory:
        client = providers.for_project(project)
        if client is None or project.space != client.space:
            raise HTTPException(409, "No backend credential is configured for this project's space.")
        return ProjectMemory(project, client)

    def connected_project(scope: ProjectMemory = Depends(scoped_project)):
        scope.client.verify()
        return scope

    def safe_recall(data: Cue, scope: ProjectMemory = Depends(scoped_project)):
        reject_sensitive(data.cue)
        scope.client.verify()
        return data, scope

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
        client = providers.for_project(project)
        return {
            "id": project.id, "name": project.name, "repository": project.repository, "space": project.space,
            "created_at": project.created_at,
            "credential_configured": client is not None and client.space == project.space and client.configured,
        }

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    readiness_probe = None
    readiness_stage = "queued"

    def probe_database():
        nonlocal readiness_stage
        readiness_stage = "connect"
        try:
            with engine.connect() as connection:
                readiness_stage = "probe"
                connection.execute(text("SELECT 1"))
        except Exception as error:
            if web is not None:
                log_database_failure(error, phase="readiness", stage=readiness_stage)
            return False
        return True

    @app.get("/api/ready")
    async def readiness():
        nonlocal readiness_probe, readiness_stage
        # Keep one in-flight check per process. The HTTP deadline does not
        # cancel synchronous driver work or start additional pool checkouts.
        if readiness_probe is None or readiness_probe.done():
            readiness_stage = "queued"
            readiness_probe = asyncio.get_running_loop().run_in_executor(None, probe_database)
        probe = readiness_probe
        done, _ = await asyncio.wait({probe}, timeout=READINESS_TIMEOUT_SECONDS)
        if not done:
            if web is not None:
                logger.warning("event=readiness_failure stage=%s category=deadline_exceeded status=503 timeout_ms=%s",
                               readiness_stage, round(READINESS_TIMEOUT_SECONDS * 1000))
        elif probe.result():
            return {"status": "ready"}
        return JSONResponse({"status": "unavailable"}, status_code=503)

    @protected.get("/api/geniffy/status")
    def status():
        client = providers.diagnostic
        if client is None:
            return {"space": "", "key_configured": False, "connected": False,
                    "message": "No default Geniffy provider is configured."}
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

    @protected.get("/api/projects")
    def projects(db: Session = Depends(session)):
        return [project_info(project) for project in db.scalars(select(Project).order_by(Project.created_at))]

    @protected.post("/api/projects", status_code=201)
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

    @protected.get("/api/projects/{project_id}")
    def project(project: Project = Depends(get_project)):
        return project_info(project)

    @protected.patch("/api/projects/{project_id}")
    def update_project(data: ProjectMetadata, project: Project = Depends(get_project), db: Session = Depends(session)):
        if SECRET.search(data.model_dump_json()):
            raise HTTPException(422, "Remove credentials from project metadata.")
        project.name = data.name
        project.repository = data.repository
        db.commit()
        return project_info(project)

    @protected.get("/api/projects/{project_id}/memories")
    def records(
        scope: ProjectMemory = Depends(connected_project), category: Category | None = None,
        agent: str | None = Query(default=None, max_length=200),
        limit: int = Query(default=20, ge=1, le=30), cursor: int = Query(default=0, ge=0),
        view: Literal["full", "summary"] = "full",
    ):
        return memory.list_records(scope.client, scope.project, summary=view == "summary", kind=category,
                                   agent=agent, limit=limit, cursor=cursor)

    @protected.post("/api/projects/{project_id}/memories", status_code=201)
    def submit_record(data: MemoryInput, response: Response, scope: ProjectMemory = Depends(connected_project)):
        result = memory.submit(scope.client, scope.project, data)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @protected.get("/api/projects/{project_id}/memories/{memory_id}")
    def record(memory_id: RecordId, scope: ProjectMemory = Depends(connected_project)):
        return memory.detail(scope.client, scope.project, memory_id)

    @protected.delete("/api/projects/{project_id}/memories/{memory_id}", status_code=204)
    def delete_record(memory_id: RecordId, scope: ProjectMemory = Depends(connected_project)):
        memory.delete_source(scope.client, scope.project, memory_id)

    @protected.get("/api/projects/{project_id}/handoffs")
    def handoffs(scope: ProjectMemory = Depends(connected_project), cursor: int = Query(default=0, ge=0)):
        return memory.list_records(scope.client, scope.project, kind=Category.HANDOFF, cursor=cursor, limit=20)

    @protected.post("/api/projects/{project_id}/handoffs", status_code=201)
    def submit_handoff(data: HandoffInput, response: Response, scope: ProjectMemory = Depends(connected_project)):
        result = memory.submit(scope.client, scope.project, data)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @protected.patch("/api/projects/{project_id}/handoffs/{memory_id}")
    def update_handoff(memory_id: RecordId, data: HandoffInput, scope: ProjectMemory = Depends(connected_project)):
        previous = memory.detail(scope.client, scope.project, memory_id, fresh=True)
        if previous.get("type") != Category.HANDOFF:
            raise HTTPException(404, "No handoff exists with that identifier.")
        if previous.get("source_text_unavailable"):
            raise HTTPException(409, "Geniffy no longer returns the structured handoff. It can still be deleted.")
        handoff = data.model_copy(update={"source_agent": previous["source_agent"]})
        return memory.submit(scope.client, scope.project, handoff, previous=previous)

    @protected.post("/api/projects/{project_id}/briefing")
    def briefing(recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, "briefing", lambda: client.request("POST", "/v1/briefing", body={"cue": data.cue}))

    @protected.post("/api/projects/{project_id}/search")
    def search(recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, "search", lambda: client.request("POST", "/v1/search", body={"q": data.cue, "limit": 20}))

    @protected.post("/api/projects/{project_id}/dead-ends")
    def dead_ends(recall=Depends(safe_recall)):
        data, (project, client) = recall

        def lookup():
            with ThreadPoolExecutor(max_workers=2) as pool:
                native = pool.submit(client.request, "POST", "/v1/skills/match", body={"text": data.cue})
                records = client.request("POST", "/v1/search", body={
                    "q": data.cue, "limit": 10, "labels": {memory.LABEL: Category.FAILED_APPROACH.value},
                })
                return {**native.result(), "memories": records.get("memories", [])}

        return measured(project, "dead ends", lookup)

    @protected.post("/api/projects/{project_id}/context")
    def context(recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, "context", lambda: client.request("POST", "/v1/context", body={"question": data.cue}))

    @protected.get("/api/projects/{project_id}/workflows/{kind}")
    def workflow_records(kind: WorkflowKind, cursor: int = Query(default=0, ge=0),
                         scope: ProjectMemory = Depends(connected_project)):
        return memory.list_records(scope.client, scope.project, workflow=kind, cursor=cursor)

    @protected.post("/api/projects/{project_id}/workflows", status_code=201)
    def submit_workflow(data: WorkflowInput, response: Response, scope: ProjectMemory = Depends(connected_project)):
        record, workflow = as_memory(data)
        result = memory.submit(scope.client, scope.project, record, workflow=workflow)
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @protected.post("/api/projects/{project_id}/workflows/{kind}/recall")
    def workflow_recall(kind: WorkflowKind, recall=Depends(safe_recall)):
        data, (project, client) = recall
        return measured(project, kind, lambda: client.request("POST", "/v1/context", body={
            "question": data.cue, "labels": {"memora_workflow": kind}, "with_sources": True,
        }))

    @protected.get("/api/projects/{project_id}/facts")
    def facts(scope: ProjectMemory = Depends(connected_project), cursor: int = Query(default=0, ge=0)):
        return scope.client.read("/v1/memories", params={"limit": 20, "cursor": cursor})

    @protected.get("/api/projects/{project_id}/facts/{fact_id}")
    def fact(fact_id: FactId, scope: ProjectMemory = Depends(connected_project)):
        return scope.client.read(f"/v1/memories/{fact_id}")

    @protected.patch("/api/projects/{project_id}/facts/{fact_id}")
    def correct(fact_id: FactId, data: Correction, scope: ProjectMemory = Depends(connected_project)):
        if SECRET.search(data.text):
            raise HTTPException(422, "Remove credentials from the correction.")
        result = scope.client.request("PATCH", f"/v1/memories/{fact_id}", body={"text": data.text})
        scope.client.invalidate_memory(redact_sources=True)
        return result

    @protected.delete("/api/projects/{project_id}/facts/{fact_id}", status_code=204)
    def forget(fact_id: FactId, scope: ProjectMemory = Depends(connected_project)):
        try:
            scope.client.request("DELETE", f"/v1/memories/{fact_id}")
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        scope.client.invalidate_memory(redact_sources=True)

    @protected.get("/api/projects/{project_id}/review")
    def review(scope: ProjectMemory = Depends(connected_project)):
        return scope.client.read("/v1/review", ttl=0)

    @protected.get("/api/projects/{project_id}/review/decided")
    def reviewed_findings(scope: ProjectMemory = Depends(connected_project)):
        return scope.client.read("/v1/findings", params={"status": "decided", "limit": 40}, ttl=0)

    @protected.get("/api/projects/{project_id}/activity")
    def activity(scope: ProjectMemory = Depends(connected_project)):
        return scope.client.read("/v1/sessions", params={"limit": 10}, ttl=20)

    @protected.get("/api/projects/{project_id}/retrievals")
    def retrievals(project: Project = Depends(get_project), db: Session = Depends(session)):
        rows = db.scalars(select(Retrieval).where(Retrieval.project_id == project.id)
                          .order_by(Retrieval.id.desc()).limit(30)).all()
        elapsed = [row.milliseconds for row in rows if row.succeeded]
        return {"average_ms": round(sum(elapsed) / len(elapsed)) if elapsed else None,
                "sample_size": len(elapsed), "items": [
                    {"id": row.id, "mode": row.mode, "milliseconds": row.milliseconds, "succeeded": row.succeeded,
                     "created_at": row.created_at} for row in rows
                ]}

    @protected.get("/api/projects/{project_id}/analytics")
    def analytics(scope: ProjectMemory = Depends(connected_project)):
        return {"categories": memory.category_counts(scope.client, scope.project), "source": "Geniffy structured sources"}

    @protected.get("/api/projects/{project_id}/benchmarks")
    def benchmarks(project: Project = Depends(get_project), db: Session = Depends(session)):
        query = select(Benchmark).where(Benchmark.project_id == project.id).order_by(Benchmark.created_at.desc())
        return [{"measurement_source": "manual", **row.measurements, "id": row.id, "created_at": row.created_at}
                for row in db.scalars(query)]

    @protected.post("/api/projects/{project_id}/benchmarks", status_code=201)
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

    app.include_router(auth.router())
    app.include_router(workspace_router(session, auth.current_user))
    app.include_router(workspace_members_router(session, auth.current_user, settings, delivery, auth.rate_limit))
    app.include_router(workspace_project_router(session, auth.current_user, PendingGeniffyProvisioner(),
                                               configured_projects=workspace_providers.configured_projects
                                               if workspace_providers else None, hosted_memory=hosted_memory,
                                               project_mcp=project_mcp,
                                               automatic_memory=settings.workspace_memory_store in {"vault", "postgres-encrypted"}))
    if workspace_providers is not None:
        app.include_router(workspace_memory_router(sessionmaker(engine), auth.current_user, workspace_providers,
                                                   loopback_only=not hosted_memory))
        if project_mcp:
            app.include_router(project_mcp_router(auth, sessionmaker(engine), workspace_providers, settings))
    app.include_router(protected)
    if web is not None:
        app.mount("/", web, name="web")
    return app


app = create_app()
