import re
import unicodedata
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Input, Short, User, Workspace, WorkspaceMembership, WorkspaceRole


class WorkspaceName(Input):
    name: Short


class WorkspaceView(BaseModel):
    id: UUID
    name: str
    slug: str
    role: WorkspaceRole
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def serialize_utc(cls, value):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def workspace_view(workspace, role):
    return WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug, role=role,
                         created_at=workspace.created_at, updated_at=workspace.updated_at)


def memberships(user_id):
    return (select(Workspace, WorkspaceMembership.role)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
            .where(WorkspaceMembership.user_id == user_id))


def member_workspace(db, user_id, workspace_id):
    result = db.execute(memberships(user_id).where(Workspace.id == str(workspace_id))).one_or_none()
    if result is None:
        raise HTTPException(404, "Workspace not found.")
    return result


def lock_workspace(db: Session, workspace_id):
    # SQLite lacks row locks. Reserve its writer before reading membership so a
    # competing change cannot commit between the permission check and the write.
    connection = db.connection()
    if connection.dialect.name == "sqlite":
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        db.execute(select(Workspace.id).where(Workspace.id == str(workspace_id)).with_for_update()).all()


def uuid_slug(name: str, identifier: UUID, fallback: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    prefix = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:48].rstrip("-") or fallback
    return f"{prefix}-{identifier.hex}"


def workspace_router(session, current_user):
    router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])

    @router.post("", status_code=201, response_model=WorkspaceView)
    def create_workspace(data: WorkspaceName, user: User = Depends(current_user), db: Session = Depends(session)):
        workspace_id = uuid4()
        workspace = Workspace(id=str(workspace_id), name=data.name,
                              slug=uuid_slug(data.name, workspace_id, "workspace"), created_by=user.id)
        db.add(workspace)
        db.flush()
        db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace.id, user_id=user.id,
                                   role=WorkspaceRole.OWNER, owner_workspace_id=workspace.id))
        db.commit()
        return workspace_view(workspace, WorkspaceRole.OWNER)

    @router.get("", response_model=list[WorkspaceView])
    def list_workspaces(user: User = Depends(current_user), db: Session = Depends(session)):
        return [workspace_view(workspace, role) for workspace, role in db.execute(
            memberships(user.id).order_by(Workspace.name, Workspace.id),
        )]

    @router.get("/{workspace_id}", response_model=WorkspaceView)
    def get_workspace(workspace_id: UUID, user: User = Depends(current_user), db: Session = Depends(session)):
        return workspace_view(*member_workspace(db, user.id, workspace_id))

    @router.patch("/{workspace_id}", response_model=WorkspaceView)
    def rename_workspace(workspace_id: UUID, data: WorkspaceName, user: User = Depends(current_user),
                         db: Session = Depends(session)):
        lock_workspace(db, workspace_id)
        workspace, role = member_workspace(db, user.id, workspace_id)
        if role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
            raise HTTPException(403, "Only workspace owners and admins can rename a workspace.")
        workspace.name = data.name
        db.commit()
        return workspace_view(workspace, role)

    return router
