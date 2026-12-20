from ipaddress import ip_address
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field
from sqlalchemy import select

from . import memory
from .geniffy import reject_sensitive
from .models import Category, Cue, Input, MemoryInput, WorkspaceMembership, WorkspaceProject
from .project_provisioning import PendingGeniffyProvisioner


class MemoryPage(Input):
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=30)
    category: Category | None = None


def workspace_memory_router(sessions, current_user, providers, *, loopback_only):
    router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}", tags=["workspace memory"])

    def project_scope(workspace_id: UUID, project_id: UUID, request: Request):
        if loopback_only:
            try:
                local = ip_address(request.client.host).is_loopback if request.client else False
            except ValueError:
                local = False
            if not local:
                raise HTTPException(404, "Project memory not found.")
        workspace, project = str(workspace_id), str(project_id)
        expected_space = PendingGeniffyProvisioner().reserve(project_id).space

        def authorize():
            # Memory workflows can perform multiple reads on separate threads. Each
            # check uses a fresh session so a removed member cannot reuse a cached grant.
            user = current_user(request)
            with sessions() as db:
                bound = db.scalar(select(WorkspaceProject).join(
                    WorkspaceMembership, WorkspaceMembership.workspace_id == WorkspaceProject.workspace_id,
                ).where(WorkspaceMembership.user_id == user.id, WorkspaceProject.workspace_id == workspace,
                        WorkspaceProject.id == project, WorkspaceProject.archived_at.is_(None)))
                if bound is None:
                    raise HTTPException(404, "Workspace project not found.")
                if bound.provider_space != expected_space:
                    raise HTTPException(409, "Project memory space does not match its reservation.")
                return bound

        bound = authorize()
        if (request.method != "GET" and request.query_params
                or any(name in request.headers for name in ("x-geniffy-space", "x-geniffy-key", "x-provider-url"))):
            raise HTTPException(422, "Use the workspace project's assigned provider configuration.")
        return bound, authorize

    @router.get("/memories")
    def records(page: MemoryPage = Query(), scope=Depends(project_scope)):
        project, authorize = scope
        client = providers.bind(project, authorize, sessions)
        result = memory.list_records(client, project, summary=True, kind=page.category,
                                     cursor=page.cursor, limit=page.limit)
        authorize()
        return result

    @router.post("/memories", status_code=201)
    def save(data: MemoryInput, response: Response, scope=Depends(project_scope)):
        reject_sensitive(data.model_dump())
        project, authorize = scope
        client = providers.bind(project, authorize, sessions)
        result = memory.submit(client, project, data)
        authorize()
        if result.get("duplicate"):
            response.status_code = 200
        return result

    @router.post("/search")
    def search(data: Cue, scope=Depends(project_scope)):
        reject_sensitive(data.cue)
        project, authorize = scope
        client = providers.bind(project, authorize, sessions)
        result = client.request("POST", "/v1/search", body={"q": data.cue, "limit": 20})
        authorize()
        if not isinstance(result.get("memories"), list) or not all(isinstance(hit, dict) for hit in result["memories"]):
            raise HTTPException(502, "Geniffy did not return the expected search results.")
        return {"memories": result["memories"]}

    return router
