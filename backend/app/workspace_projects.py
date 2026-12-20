from datetime import datetime, timezone
from typing import Literal, NamedTuple
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, HttpUrl, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .geniffy import reject_sensitive
from .models import Input, ProjectMcpToken, ProvisioningJob, Short, User, WorkspaceProject, WorkspaceRole, utc_now
from .project_provisioning import ProjectProvisioner, enqueue_provisioning
from .workspaces import lock_workspace, member_workspace, uuid_slug


class ProjectRepository(Input):
    repository_url: HttpUrl | None = None

    @field_validator("repository_url")
    @classmethod
    def public_repository_url(cls, value):
        if value and (value.username is not None or value.password is not None):
            raise ValueError("Repository URLs must not contain credentials.")
        return value


class NewWorkspaceProject(ProjectRepository):
    name: Short


class EditWorkspaceProject(ProjectRepository):
    name: Short | None = None

    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("Supply a project name or repository URL.")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("A project name is required.")
        return self


class WorkspaceProjectView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    repository_url: str | None
    slug: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    provider_status: Literal["pending_provisioning", "ready"]
    memory_configured: bool = False
    mcp_available: bool = False
    memory_setup: Literal["waiting", "retrying", "needs_attention"] | None = None

    @field_validator("created_at", "updated_at", "archived_at")
    @classmethod
    def serialize_utc(cls, value):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class WorkspaceAccess(NamedTuple):
    workspace_id: str
    user_id: str
    role: WorkspaceRole


def require_project_manager(access: WorkspaceAccess):
    if access.role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
        raise HTTPException(403, "Only workspace owners and admins can manage projects.")


def workspace_project_router(session, current_user, provisioner: ProjectProvisioner, *,
                             configured_projects=None, hosted_memory=False, project_mcp=False,
                             automatic_memory=False):
    router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects", tags=["workspace projects"])

    def view(project, configured):
        result = WorkspaceProjectView.model_validate(project)
        if project.id in configured:
            result.memory_configured = True
            result.mcp_available = project_mcp
            if hosted_memory:
                result.provider_status = "ready"
        return result

    def views(db, projects):
        configured = configured_projects(db, projects) if configured_projects else set()
        return [view(project, configured) for project in projects]

    def workspace_access(workspace_id: UUID, request: Request, user: User = Depends(current_user),
                         db: Session = Depends(session)):
        if request.method in {"POST", "PATCH"}:
            lock_workspace(db, workspace_id)
        workspace, role = member_workspace(db, user.id, workspace_id)
        return WorkspaceAccess(workspace.id, user.id, role)

    def project_access(project_id: UUID, access: WorkspaceAccess = Depends(workspace_access),
                       db: Session = Depends(session)):
        project = db.scalar(select(WorkspaceProject).where(
            WorkspaceProject.workspace_id == access.workspace_id, WorkspaceProject.id == str(project_id),
        ))
        if project is None:
            raise HTTPException(404, "Project not found.")
        return project

    def managed_project(project: WorkspaceProject = Depends(project_access),
                        access: WorkspaceAccess = Depends(workspace_access)):
        require_project_manager(access)
        return project

    @router.post("", status_code=201, response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def create_project(data: NewWorkspaceProject, access: WorkspaceAccess = Depends(workspace_access),
                       db: Session = Depends(session)):
        require_project_manager(access)
        reject_sensitive(data.model_dump(mode="json"))
        project_id = uuid4()
        reservation = provisioner.reserve(project_id)
        project = WorkspaceProject(id=str(project_id), workspace_id=access.workspace_id, name=data.name,
                                   repository_url=str(data.repository_url) if data.repository_url else None,
                                   slug=uuid_slug(data.name, project_id, "project"), created_by=access.user_id,
                                   provider_space=reservation.space, provider_status=reservation.status)
        db.add(project)
        enqueue_provisioning(db, project.id)
        db.commit()
        return views(db, [project])[0]

    @router.get("", response_model=list[WorkspaceProjectView], response_model_exclude_defaults=True)
    def list_projects(access: WorkspaceAccess = Depends(workspace_access), db: Session = Depends(session)):
        projects = db.scalars(select(WorkspaceProject).where(WorkspaceProject.workspace_id == access.workspace_id)
                              .order_by(WorkspaceProject.archived_at.is_not(None), WorkspaceProject.name, WorkspaceProject.id)).all()
        return views(db, projects)

    @router.get("/{project_id}", response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def get_project(project: WorkspaceProject = Depends(project_access), db: Session = Depends(session)):
        result = views(db, [project])[0]
        if automatic_memory and not result.memory_configured and project.archived_at is None:
            status = db.scalar(select(ProvisioningJob.status).where(ProvisioningJob.project_id == project.id)
                               .order_by(ProvisioningJob.created_at.desc(), ProvisioningJob.id.desc()).limit(1))
            result.memory_setup = {
                "retryable_failure": "retrying", "operator_review": "needs_attention",
                "permanently_failed": "needs_attention", "ready": "needs_attention",
            }.get(status, "waiting")
        return result

    @router.patch("/{project_id}", response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def edit_project(data: EditWorkspaceProject, project: WorkspaceProject = Depends(managed_project),
                     db: Session = Depends(session)):
        changes = data.model_dump(mode="json", exclude_unset=True)
        reject_sensitive(changes)
        if "name" in changes:
            project.name = changes["name"]
        if "repository_url" in changes:
            project.repository_url = changes["repository_url"]
        db.commit()
        return views(db, [project])[0]

    @router.post("/{project_id}/archive", response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def archive_project(project: WorkspaceProject = Depends(managed_project), db: Session = Depends(session)):
        if project.archived_at is None:
            project.archived_at = utc_now()
            db.execute(update(ProjectMcpToken).where(ProjectMcpToken.project_id == project.id,
                                                     ProjectMcpToken.revoked_at.is_(None))
                       .values(revoked_at=project.archived_at))
            db.commit()
        return views(db, [project])[0]

    @router.post("/{project_id}/restore", response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def restore_project(project: WorkspaceProject = Depends(managed_project), db: Session = Depends(session)):
        if project.archived_at is not None:
            project.archived_at = None
            db.commit()
        return views(db, [project])[0]

    return router
