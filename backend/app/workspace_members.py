import hashlib
import logging
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .auth import TOKEN
from .models import (AgentProjectGrant, Input, ProjectMcpToken, User, UserSession, WorkspaceInvitation, WorkspaceMembership,
                     WorkspaceProject, WorkspaceRole, utc_now)
from .workspaces import lock_workspace, member_workspace

INVITATION_LIFETIME = timedelta(days=7)
AssignableRole = Literal["admin", "member"]
InvitationStatus = Literal["pending", "accepted", "declined", "revoked", "expired"]


class RoleChange(Input):
    role: AssignableRole


class InvitationCreate(RoleChange):
    email: Annotated[EmailStr, Field(max_length=254)]

    @field_validator("email")
    @classmethod
    def normalize_invited_email(cls, value):
        email = value.casefold()
        if len(email) > 254:
            raise ValueError("Email is too long.")
        return email


class OwnershipTransfer(Input):
    user_id: UUID


class InvitationResponse(Input):
    token: SecretStr


class MemberView(BaseModel):
    user_id: UUID
    email: str
    role: WorkspaceRole
    joined_at: datetime


class InvitationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    invited_email: str
    invited_role: AssignableRole
    status: InvitationStatus
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    declined_at: datetime | None
    revoked_at: datetime | None

    @field_validator("created_at", "expires_at", "accepted_at", "declined_at", "revoked_at")
    @classmethod
    def serialize_utc(cls, value):
        return as_utc(value) if value is not None else None


class CreatedInvitation(InvitationView):
    development_link: str | None = None
    delivery_status: Literal["submitted", "unconfirmed"] | None = None


class InvitationResult(BaseModel):
    workspace_id: UUID
    status: Literal["accepted", "declined"]


def as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def effective_status(invitation, now):
    if invitation.status == "pending" and as_utc(invitation.expires_at) <= now:
        return "expired"
    return invitation.status


def require_pending(invitation, now):
    if effective_status(invitation, now) != "pending":
        raise HTTPException(409, "This invitation is no longer pending.")


def digest_token(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def manager(role):
    if role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
        raise HTTPException(403, "Only workspace owners and admins can manage invitations.")


def owner(role):
    if role != WorkspaceRole.OWNER:
        raise HTTPException(403, "Only the workspace owner can perform this action.")


def membership_for(db, workspace_id, user_id):
    return db.scalar(select(WorkspaceMembership).where(
        WorkspaceMembership.workspace_id == workspace_id, WorkspaceMembership.user_id == user_id,
    ))


def target_membership(db, workspace_id, user_id):
    membership = membership_for(db, workspace_id, str(user_id))
    if membership is None:
        raise HTTPException(404, "Workspace member not found.")
    return membership


class InvitationAccessLogFilter(logging.Filter):
    def filter(self, record):
        # Uvicorn's access log receives (address, method, path, protocol, status).
        # Keep secrets out even if a client sends a token in a legacy URL.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and str(args[2]).startswith("/api/invitations/"):
            path = args[2]
            if path not in {"/api/invitations/accept", "/api/invitations/decline"}:
                record.args = (*args[:2], "/api/invitations/[redacted]", *args[3:])
        return True


def workspace_members_router(session, current_user, settings, delivery, rate_limit):
    router = APIRouter(prefix="/api", tags=["workspace memberships"])
    access_log = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, InvitationAccessLogFilter) for item in access_log.filters):
        access_log.addFilter(InvitationAccessLogFilter())

    def write_access(workspace_id: UUID, user: User = Depends(current_user), db: Session = Depends(session)):
        lock_workspace(db, workspace_id)
        return member_workspace(db, user.id, workspace_id)

    @router.get("/workspaces/{workspace_id}/members", response_model=list[MemberView])
    def list_members(workspace_id: UUID, user: User = Depends(current_user), db: Session = Depends(session)):
        workspace, _ = member_workspace(db, user.id, workspace_id)
        rows = db.execute(select(WorkspaceMembership, User.email).join(User, User.id == WorkspaceMembership.user_id)
                          .where(WorkspaceMembership.workspace_id == workspace.id).order_by(User.email))
        return [MemberView(user_id=row.user_id, email=email, role=row.role, joined_at=as_utc(row.joined_at))
                for row, email in rows]

    @router.patch("/workspaces/{workspace_id}/members/{user_id}", status_code=204)
    def change_role(user_id: UUID, data: RoleChange, access=Depends(write_access), db: Session = Depends(session)):
        workspace, role = access
        owner(role)
        target = target_membership(db, workspace.id, user_id)
        if target.role == WorkspaceRole.OWNER:
            raise HTTPException(409, "Use ownership transfer to change the owner's role.")
        if target.role != data.role and data.role == WorkspaceRole.MEMBER:
            db.execute(delete(AgentProjectGrant).where(AgentProjectGrant.membership_id == target.id))
        target.role = data.role
        db.commit()
        return Response(status_code=204)

    @router.delete("/workspaces/{workspace_id}/members/{user_id}", status_code=204)
    def remove_member(user_id: UUID, access=Depends(write_access), db: Session = Depends(session)):
        workspace, role = access
        if role == WorkspaceRole.MEMBER:
            raise HTTPException(403, "Only workspace owners and admins can remove members.")
        target = target_membership(db, workspace.id, user_id)
        if role == WorkspaceRole.ADMIN and target.role != WorkspaceRole.MEMBER:
            raise HTTPException(403, "Admins can only remove ordinary members.")
        if target.role == WorkspaceRole.OWNER:
            raise HTTPException(409, "Transfer ownership before removing the owner.")
        db.execute(update(ProjectMcpToken).where(
            ProjectMcpToken.revoked_at.is_(None),
            ProjectMcpToken.project_id.in_(select(WorkspaceProject.id).where(WorkspaceProject.workspace_id == workspace.id)),
            ProjectMcpToken.session_digest.in_(select(UserSession.token_hash).where(UserSession.user_id == target.user_id)),
        ).values(revoked_at=utc_now()))
        db.delete(target)
        db.commit()
        return Response(status_code=204)

    @router.post("/workspaces/{workspace_id}/transfer-ownership", status_code=204)
    def transfer_ownership(data: OwnershipTransfer, access=Depends(write_access),
                           user: User = Depends(current_user), db: Session = Depends(session)):
        workspace, role = access
        owner(role)
        target = target_membership(db, workspace.id, data.user_id)
        if target.user_id == user.id or db.get(User, target.user_id).status != "active":
            raise HTTPException(409, "Choose another active workspace member.")
        previous = target_membership(db, workspace.id, user.id)
        previous.role = WorkspaceRole.ADMIN
        previous.owner_workspace_id = None
        # Release the unique marker before setting it on the target. The deferred
        # workspace foreign key still requires an owner when the transaction commits.
        db.flush()
        target.role = WorkspaceRole.OWNER
        target.owner_workspace_id = workspace.id
        db.commit()
        return Response(status_code=204)

    @router.post("/workspaces/{workspace_id}/invitations", status_code=201, response_model=CreatedInvitation,
                 response_model_exclude_none=True)
    def create_invitation(data: InvitationCreate, request: Request, access=Depends(write_access),
                          user: User = Depends(current_user), db: Session = Depends(session)):
        workspace, role = access
        manager(role)
        if role == WorkspaceRole.ADMIN and data.role != WorkspaceRole.MEMBER:
            raise HTTPException(403, "Admins can only invite ordinary members.")
        if settings.web_dist is not None and delivery is None:
            raise HTTPException(503, "Invitation email is not configured for this deployment.")
        if delivery is not None:
            rate_limit.check(request, "invite", 5, subject=user.id)
        invitee = db.scalar(select(User.id).where(User.email == data.email))
        if invitee and membership_for(db, workspace.id, invitee):
            raise HTTPException(409, "This account already belongs to the workspace.")
        now = utc_now()
        pending = db.scalar(select(WorkspaceInvitation).where(
            WorkspaceInvitation.workspace_id == workspace.id, WorkspaceInvitation.invited_email == data.email,
            WorkspaceInvitation.status == "pending",
        ))
        if pending:
            if effective_status(pending, now) == "pending":
                raise HTTPException(409, "An active invitation already exists for this email.")
            pending.status = "expired"
            db.flush()
        token = token_urlsafe(32)
        invitation = WorkspaceInvitation(id=str(uuid4()), workspace_id=workspace.id, invited_email=data.email,
                                         invited_user_id=invitee, token_digest=digest_token(token),
                                         invited_role=data.role, invited_by=user.id, created_at=now,
                                         expires_at=now + INVITATION_LIFETIME)
        db.add(invitation)
        db.commit()
        result = InvitationView.model_validate(invitation).model_dump()
        link = f"{settings.frontend_origin}/invitations/accept#token={token}"
        if settings.dev_invitation_links:
            result["development_link"] = link
        elif delivery is not None:
            # The DB row commits before the link leaves MEMORA. If submission
            # is uncertain, an owner can revoke the pending invitation and reissue.
            db.close()
            result["delivery_status"] = delivery.send(result["id"], data.email, link)
        return result

    @router.get("/workspaces/{workspace_id}/invitations", response_model=list[InvitationView])
    def list_invitations(workspace_id: UUID, user: User = Depends(current_user), db: Session = Depends(session)):
        workspace, role = member_workspace(db, user.id, workspace_id)
        manager(role)
        query = select(WorkspaceInvitation).where(WorkspaceInvitation.workspace_id == workspace.id)
        if role == WorkspaceRole.ADMIN:
            query = query.where(WorkspaceInvitation.invited_role == WorkspaceRole.MEMBER)
        now = utc_now()
        return [InvitationView.model_validate(row).model_copy(update={"status": effective_status(row, now)})
                for row in db.scalars(query.order_by(WorkspaceInvitation.created_at.desc(), WorkspaceInvitation.id))]

    @router.post("/workspaces/{workspace_id}/invitations/{invitation_id}/revoke", status_code=204)
    def revoke_invitation(invitation_id: UUID, access=Depends(write_access), db: Session = Depends(session)):
        workspace, role = access
        owner(role)
        invitation = db.scalar(select(WorkspaceInvitation).where(
            WorkspaceInvitation.id == str(invitation_id), WorkspaceInvitation.workspace_id == workspace.id,
        ))
        if invitation is None:
            raise HTTPException(404, "Invitation not found.")
        now = utc_now()
        require_pending(invitation, now)
        invitation.status = "revoked"
        invitation.revoked_at = now
        db.commit()
        return Response(status_code=204)

    def respond(token, user, db, *, accept):
        if not TOKEN.fullmatch(token):
            raise HTTPException(404, "Invitation not found.")
        lookup = select(WorkspaceInvitation).where(WorkspaceInvitation.token_digest == digest_token(token))
        workspace_id = db.scalar(lookup.with_only_columns(WorkspaceInvitation.workspace_id))
        if workspace_id is None:
            raise HTTPException(404, "Invitation not found.")
        lock_workspace(db, workspace_id)
        invitation = db.scalar(lookup)
        if (invitation is None or invitation.invited_email != user.email
                or invitation.invited_user_id not in {None, user.id}):
            raise HTTPException(404, "Invitation not found.")
        now = utc_now()
        require_pending(invitation, now)
        invitation.invited_user_id = user.id
        if accept:
            if membership_for(db, workspace_id, user.id):
                raise HTTPException(409, "This account already belongs to the workspace.")
            db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace_id, user_id=user.id,
                                       role=invitation.invited_role, created_at=now, joined_at=now))
            invitation.status = "accepted"
            invitation.accepted_at = now
        else:
            invitation.status = "declined"
            invitation.declined_at = now
        result = InvitationResult(workspace_id=workspace_id, status=invitation.status)
        db.commit()
        return result

    @router.post("/invitations/accept", response_model=InvitationResult)
    def accept_invitation(data: InvitationResponse, user: User = Depends(current_user), db: Session = Depends(session)):
        return respond(data.token.get_secret_value(), user, db, accept=True)

    @router.post("/invitations/decline", response_model=InvitationResult)
    def decline_invitation(data: InvitationResponse, user: User = Depends(current_user), db: Session = Depends(session)):
        return respond(data.token.get_secret_value(), user, db, accept=False)

    if settings.dev_invitation_links:
        @router.post("/invitations/{token}/accept", response_model=InvitationResult)
        def accept_development_invitation(token: str, user: User = Depends(current_user), db: Session = Depends(session)):
            return respond(token, user, db, accept=True)

        @router.post("/invitations/{token}/decline", response_model=InvitationResult)
        def decline_development_invitation(token: str, user: User = Depends(current_user), db: Session = Depends(session)):
            return respond(token, user, db, accept=False)

    return router
