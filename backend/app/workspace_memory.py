from ipaddress import ip_address
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Path, Request

from .models import Input, WorkspaceRole
from .project_memory_routes import project_memory_routes
from .project_provisioning import PendingGeniffyProvisioner
from .providers import ProjectMemory
from .workspace_projects import authorized_project
from .workspaces import member_workspace


class ReviewDecision(Input):
    action: Literal["approve", "reject", "reopen"]


class LessonReviewDecision(Input):
    action: Literal["approve", "reject"]


def workspace_memory_router(session, sessions, current_user, providers, *, loopback_only):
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
                bound = authorized_project(db, user.id, workspace, project)
                if bound.provider_space != expected_space:
                    raise HTTPException(409, "Project memory space does not match its reservation.")
                return bound

        bound = authorize()
        if (request.method != "GET" and request.query_params
                or any(name in request.query_params for name in ("space", "key", "provider_url"))
                or any(name in request.headers for name in ("x-geniffy-space", "x-geniffy-key", "x-provider-url"))):
            raise HTTPException(422, "Use the workspace project's assigned provider configuration.")
        return bound, authorize

    def get_project(scope=Depends(project_scope)):
        return scope[0]

    def connected_project(scope=Depends(project_scope)):
        project, authorize = scope
        def connect():
            return ProjectMemory(project, providers.bind(project, authorize, sessions))

        return connect

    router = project_memory_routes(session, sessions, get_project, connected_project, hosted=True,
                                   prefix="/api/workspaces/{workspace_id}/projects/{project_id}")

    def reviewer(request: Request, scope=Depends(project_scope)):
        project, authorize = scope

        def authorize_reviewer():
            bound = authorize()
            user = current_user(request)
            with sessions() as db:
                _, role = member_workspace(db, user.id, bound.workspace_id)
                if role not in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
                    raise HTTPException(403, "Only workspace owners and admins can decide project findings.")
            return bound

        authorize_reviewer()
        return providers.bind(project, authorize_reviewer, sessions), authorize_reviewer

    def submit_review(client, authorize_reviewer, path: str, action: str):
        try:
            client.request("POST", path, body={"action": action})
        except HTTPException as error:
            if error.status_code == 403:
                authorize_reviewer()
                raise HTTPException(409, "Geniffy does not allow this project's restricted key to submit review decisions.") from None
            raise
        client.invalidate_memory()
        return {"action": action}

    @router.post("/review/findings/{finding_id}")
    def decide_finding(finding_id: Annotated[int, Path(gt=0)], data: ReviewDecision, review=Depends(reviewer)):
        client, authorize_reviewer = review
        status = "decided" if data.action == "reopen" else "open"
        result = client.read("/v1/findings", params={"status": status, "limit": 40}, ttl=0)
        findings = result.get("findings")
        if not isinstance(findings, list):
            raise HTTPException(502, "Geniffy did not return the expected findings.")
        if not any(isinstance(item, dict) and str(item.get("id")) == str(finding_id) for item in findings):
            raise HTTPException(404, "Finding not found in this project review.")
        return submit_review(client, authorize_reviewer, f"/v1/findings/{finding_id}/decide", data.action)

    @router.post("/review/lessons/{lesson_id}")
    def decide_lesson(lesson_id: Annotated[int, Path(gt=0)], data: LessonReviewDecision, review=Depends(reviewer)):
        client, authorize_reviewer = review
        result = client.read("/v1/review", ttl=0)
        items = result.get("items")
        if not isinstance(items, list):
            raise HTTPException(502, "Geniffy did not return the expected review queue.")
        if not any(isinstance(item, dict) and str(item.get("id")) == str(lesson_id) for item in items):
            raise HTTPException(404, "Lesson not found in this project review queue.")
        return submit_review(client, authorize_reviewer, f"/v1/lessons/{lesson_id}/review", data.action)

    return router
