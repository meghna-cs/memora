from contextlib import asynccontextmanager
import asyncio
from datetime import datetime
from typing import Annotated
from urllib.parse import urlsplit
import logging
import os

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .auth import Authentication
from .config import PROJECT_PATTERN, Settings
from .database import DatabaseSchemaError, create_database_engine, initialize_database, log_database_failure
from .encrypted_secrets import EncryptedProjectSecrets
from .geniffy import Geniffy, SECRET, redact
from .models import Project, ProjectInput, ProjectMetadata
from .project_memory_routes import project_memory_routes
from .providers import HackathonProviders, ProjectMemory, ProjectProviders, WorkspaceProviders
from .provider_secrets import HostedProjectSecrets, RenderProjectSecrets
from .project_provisioning import PendingGeniffyProvisioner
from .account_mcp import account_mcp_router
from .project_mcp import agent_directory_router, project_mcp_router
from .vault_secrets import VaultProjectSecrets
from .workspace_projects import workspace_project_router
from .workspace_memory import workspace_memory_router
from .workspaces import workspace_router
from .workspace_members import workspace_members_router
from .web import WebBuild
from .invitation_delivery import InvitationDelivery

ProjectId = Annotated[str, Path(pattern=PROJECT_PATTERN)]
logger = logging.getLogger(__name__)
READINESS_TIMEOUT_SECONDS = 3.0


def create_app(settings=None, *, transport=None, providers: ProjectProviders | None = None, invitation_transport=None):
    if any(name in os.environ for name in ("GENIFFY_MASTER_API_KEY", "MEMORA_GENIFFY_OPERATOR_KEY",
                                           "MEMORA_VAULT_WORKER_TOKEN")):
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
        CORSMiddleware, allow_origins=[settings.frontend_origin], allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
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
        def connect():
            scope.client.verify()
            return scope

        return connect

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

    app.include_router(auth.router())
    app.include_router(agent_directory_router(session, auth.current_user))
    app.include_router(workspace_router(session, auth.current_user))
    app.include_router(workspace_members_router(session, auth.current_user, settings, delivery, auth.rate_limit))
    app.include_router(workspace_project_router(session, auth.current_user, PendingGeniffyProvisioner(),
                                               configured_projects=workspace_providers.configured_projects
                                               if workspace_providers else None, hosted_memory=hosted_memory,
                                               project_configuration=workspace_providers.project_configuration
                                               if hosted_memory else None,
                                               project_mcp=project_mcp,
                                               project_creation_enabled=settings.project_creation_enabled,
                                               max_projects_per_account=settings.max_projects_per_account,
                                               max_projects_total=settings.max_projects_total,
                                               managed_geniffy_binding=settings.managed_geniffy_binding))
    if workspace_providers is not None:
        app.include_router(workspace_memory_router(session, sessionmaker(engine), auth.current_user, workspace_providers,
                                                   loopback_only=not hosted_memory))
        if project_mcp:
            app.include_router(account_mcp_router(auth, sessionmaker(engine), workspace_providers, settings))
            app.include_router(project_mcp_router(auth, sessionmaker(engine), workspace_providers, settings))
    protected.include_router(project_memory_routes(session, sessionmaker(engine), get_project, connected_project,
                                                   prefix="/api/projects/{project_id}"))
    app.include_router(protected)
    if web is not None:
        app.mount("/", web, name="web")
    return app


app = create_app()
