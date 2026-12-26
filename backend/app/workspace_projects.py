from datetime import datetime, timezone
from typing import Literal, NamedTuple
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, HttpUrl, field_validator, model_validator
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from .geniffy import reject_sensitive
from .models import (
    AgentProjectGrant, Input, ProjectMcpToken, ProvisioningJob, Short, User, UserSession, WorkspaceMembership, WorkspaceProject,
    WorkspaceProjectGrant, WorkspaceRole, utc_now,
)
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
    memory_setup: Literal["queued", "provisioning", "retrying", "needs_attention"] | None = None
    memory_blocker: Literal["credential_missing", "space_mismatch", "expiry_missing", "credential_expired",
                            "secret_missing", "secret_unreadable"] | None = None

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


def project_visible(user_id):
    granted = select(WorkspaceProjectGrant.project_id).where(
        WorkspaceProjectGrant.project_id == WorkspaceProject.id,
        WorkspaceProjectGrant.membership_id == WorkspaceMembership.id,
    ).correlate(WorkspaceProject, WorkspaceMembership).exists()
    return select(WorkspaceMembership.id).where(
        WorkspaceMembership.workspace_id == WorkspaceProject.workspace_id, WorkspaceMembership.user_id == user_id,
        or_(WorkspaceMembership.role.in_((WorkspaceRole.OWNER, WorkspaceRole.ADMIN)), granted),
    ).correlate(WorkspaceProject).exists()


def authorized_project(db, user_id, workspace_id, project_id, *, include_archived=False):
    query = select(WorkspaceProject).where(WorkspaceProject.id == str(project_id),
                                           WorkspaceProject.workspace_id == str(workspace_id), project_visible(user_id))
    if not include_archived:
        query = query.where(WorkspaceProject.archived_at.is_(None))
    project = db.scalar(query)
    if project is None:
        raise HTTPException(404, "Workspace project not found.")
    return project


def workspace_project_router(session, current_user, provisioner: ProjectProvisioner, *,
                             configured_projects=None, hosted_memory=False, project_mcp=False,
                             managed_geniffy_binding=None, project_configuration=None,
                             project_creation_enabled=True, max_projects_per_account=3, max_projects_total=50):
    router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects", tags=["workspace projects"])

    latest_job = select(ProvisioningJob.status).where(ProvisioningJob.project_id == WorkspaceProject.id).order_by(
        ProvisioningJob.created_at.desc(), ProvisioningJob.id.desc(),
    ).limit(1).correlate(WorkspaceProject).scalar_subquery()

    def view(project, configured, status=None):
        result = WorkspaceProjectView.model_validate(project)
        if project.id in configured:
            result.memory_configured = True
            result.mcp_available = project_mcp
            if hosted_memory:
                result.provider_status = "ready"
        elif project.provider_account_binding and project.archived_at is None:
            result.memory_setup = {
                "queued": "queued", "running": "provisioning", "verifying": "provisioning",
                "retryable_failure": "retrying",
            }.get(status, "needs_attention")
        return result

    def views(db, projects):
        configured = configured_projects(db, projects) if configured_projects else set()
        pending = [project.id for project in projects if project.provider_account_binding
                   and project.archived_at is None and project.id not in configured]
        statuses = dict(db.execute(select(WorkspaceProject.id, latest_job).where(
            WorkspaceProject.id.in_(pending),
        )).all()) if pending else {}
        return [view(project, configured, statuses.get(project.id)) for project in projects]

    def workspace_access(workspace_id: UUID, request: Request, user: User = Depends(current_user),
                         db: Session = Depends(session)):
        if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
            lock_workspace(db, workspace_id)
        workspace, role = member_workspace(db, user.id, workspace_id)
        return WorkspaceAccess(workspace.id, user.id, role)

    def project_access(project_id: UUID, access: WorkspaceAccess = Depends(workspace_access),
                       db: Session = Depends(session)):
        return authorized_project(db, access.user_id, access.workspace_id, project_id, include_archived=True)

    def managed_project(project: WorkspaceProject = Depends(project_access),
                        access: WorkspaceAccess = Depends(workspace_access)):
        require_project_manager(access)
        return project

    @router.post("", status_code=201, response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def create_project(data: NewWorkspaceProject, access: WorkspaceAccess = Depends(workspace_access),
                       db: Session = Depends(session)):
        require_project_manager(access)
        reject_sensitive(data.model_dump(mode="json"))
        if not project_creation_enabled:
            raise HTTPException(503, "Project creation is temporarily paused. Try again later.")
        # A database-wide admission lock serializes counts across processes and workspaces.
        # SQLite already holds its writer reservation from workspace_access.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 0x4D454D4F52415052})
        project_count = select(func.count()).select_from(WorkspaceProject)
        if db.scalar(project_count.where(WorkspaceProject.created_by == access.user_id)) >= max_projects_per_account:
            raise HTTPException(409, f"Your account has reached its limit of {max_projects_per_account} projects. "
                                     "Archived and failed projects count toward this limit.")
        if db.scalar(project_count) >= max_projects_total:
            raise HTTPException(409, "MEMORA has reached its total project limit. Contact the operator for access.")
        project_id = uuid4()
        reservation = provisioner.reserve(project_id)
        project = WorkspaceProject(id=str(project_id), workspace_id=access.workspace_id, name=data.name,
                                   repository_url=str(data.repository_url) if data.repository_url else None,
                                   slug=uuid_slug(data.name, project_id, "project"), created_by=access.user_id,
                                   provider_space=reservation.space, provider_status=reservation.status,
                                   provider_account_binding=str(managed_geniffy_binding) if managed_geniffy_binding else None)
        db.add(project)
        enqueue_provisioning(db, project.id)
        membership_id = db.scalar(select(WorkspaceMembership.id).where(
            WorkspaceMembership.workspace_id == access.workspace_id, WorkspaceMembership.user_id == access.user_id))
        db.add(WorkspaceProjectGrant(project_id=project.id, membership_id=membership_id))
        db.commit()
        return view(project, set(), "queued") if managed_geniffy_binding else views(db, [project])[0]

    @router.get("", response_model=list[WorkspaceProjectView], response_model_exclude_defaults=True)
    def list_projects(access: WorkspaceAccess = Depends(workspace_access), db: Session = Depends(session)):
        projects = db.scalars(select(WorkspaceProject).where(WorkspaceProject.workspace_id == access.workspace_id,
                                                            project_visible(access.user_id))
                              .order_by(WorkspaceProject.archived_at.is_not(None), WorkspaceProject.name, WorkspaceProject.id)).all()
        return views(db, projects)

    @router.get("/{project_id}", response_model=WorkspaceProjectView, response_model_exclude_defaults=True)
    def get_project(project: WorkspaceProject = Depends(project_access), db: Session = Depends(session)):
        if project_configuration and project.archived_at is None:
            configuration = project_configuration(db, project)
            status = db.scalar(select(latest_job).select_from(WorkspaceProject).where(
                WorkspaceProject.id == project.id,
            )) if project.provider_account_binding and configuration != "ready" else None
            result = view(project, {project.id} if configuration == "ready" else set(), status)
            if configuration != "ready":
                result.memory_blocker = configuration
                if project.provider_account_binding is None and configuration != "credential_missing":
                    result.memory_setup = "needs_attention"
        else:
            result = views(db, [project])[0]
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
            db.execute(delete(AgentProjectGrant).where(AgentProjectGrant.project_id == project.id))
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

    @router.get("/{project_id}/access", response_model=list[UUID])
    def project_grants(project: WorkspaceProject = Depends(managed_project), db: Session = Depends(session)):
        return list(db.scalars(select(WorkspaceMembership.user_id).join(WorkspaceProjectGrant).where(
            WorkspaceProjectGrant.project_id == project.id, WorkspaceMembership.workspace_id == project.workspace_id,
        )))

    def change_access(project, user_id, grant, db):
        membership = db.scalar(select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == project.workspace_id, WorkspaceMembership.user_id == str(user_id),
        ))
        if membership is None:
            raise HTTPException(404, "Workspace member not found.")
        if membership.role != WorkspaceRole.MEMBER:
            raise HTTPException(409, "Workspace owners and admins already have project access.")
        existing = db.get(WorkspaceProjectGrant, (project.id, membership.id))
        if grant and existing is None:
            db.add(WorkspaceProjectGrant(project_id=project.id, membership_id=membership.id))
        if not grant:
            db.execute(delete(AgentProjectGrant).where(AgentProjectGrant.project_id == project.id,
                        AgentProjectGrant.membership_id == membership.id))
        if not grant and existing is not None:
            db.delete(existing)
        if not grant or existing is None:
            db.execute(update(ProjectMcpToken).where(
                ProjectMcpToken.project_id == project.id, ProjectMcpToken.revoked_at.is_(None),
                ProjectMcpToken.session_digest.in_(select(UserSession.token_hash).where(UserSession.user_id == str(user_id))),
            ).values(revoked_at=utc_now()))
        db.commit()

    @router.put("/{project_id}/access/{user_id}", status_code=204)
    def grant_project_access(user_id: UUID, project: WorkspaceProject = Depends(managed_project),
                             db: Session = Depends(session)):
        change_access(project, user_id, True, db)

    @router.delete("/{project_id}/access/{user_id}", status_code=204)
    def revoke_project_access(user_id: UUID, project: WorkspaceProject = Depends(managed_project),
                              db: Session = Depends(session)):
        change_access(project, user_id, False, db)

    return router
