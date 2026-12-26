"""Membership-checked access to a project's native Geniffy MCP connection."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import timedelta
from hashlib import sha256
import hmac
import json
import logging
import re
from secrets import token_urlsafe
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .geniffy import SENSITIVE, mcp_json_messages, mcp_reply, mcp_sse_frames, mcp_sse_messages, reject_sensitive
from .models import AgentConnection, Input, ProjectMcpToken, User, UserSession, Workspace, WorkspaceProject, as_utc, utc_now
from .workspaces import lock_workspace
from .workspace_projects import authorized_project, project_visible


GRANT_SECONDS = 8 * 60 * 60
MAX_REQUEST = 256_000
logger = logging.getLogger(__name__)


class AgentConnectionInput(Input):
    agent: Literal["codex", "claude", "gemini"]


def invalidate_restored_access(connection):
    """Purge restored authentication state in the caller's offline recovery transaction."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL search_path = pg_catalog, public, pg_temp"))
        connection.execute(text("LOCK TABLE public.user_session, public.project_mcp_token, public.agent_connection IN SHARE ROW EXCLUSIVE MODE"))
    tokens = connection.execute(delete(ProjectMcpToken)).rowcount
    tokens += connection.execute(delete(AgentConnection)).rowcount
    sessions = connection.execute(delete(UserSession)).rowcount
    if (connection.scalar(select(UserSession.token_hash).limit(1)) is not None
            or connection.scalar(select(ProjectMcpToken.id).limit(1)) is not None):
        raise RuntimeError("Restored authentication records remain.")
    return sessions, tokens


def response_result(body, media_type, request_id):
    if not body or type(request_id) not in (int, str):
        return None
    messages = (mcp_json_messages(body) if media_type == "application/json" else
                (message for frame in mcp_sse_frames((body,)) for message in mcp_sse_messages(frame)))
    reply = mcp_reply(messages, request_id)
    return reply.get("result") if reply else None


class MCPGrants:
    def __init__(self, signing_key):
        self.key = signing_key.get_secret_value().encode()

    def sign(self, kind, values):
        payload = urlsafe_b64encode(json.dumps(values, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.digest(self.key, f"{kind}:{payload}".encode(), "sha256").hex()
        return f"{payload}.{signature}"

    def verify(self, kind, token):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,1000}\.[a-f0-9]{64}", token):
            raise HTTPException(401, "A valid project MCP credential is required.")
        payload, signature = token.split(".")
        expected = hmac.digest(self.key, f"{kind}:{payload}".encode(), "sha256").hex()
        if not hmac.compare_digest(expected, signature):
            raise HTTPException(401, "A valid project MCP credential is required.")
        return json.loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def token_info(row):
    def timestamp(value):
        return int(as_utc(value).timestamp()) if value else None

    return {"id": row.id, "expires_at": timestamp(row.expires_at),
            "connected_at": timestamp(row.connected_at), "agent": row.agent,
            "tool_count": row.tool_count, "last_operation_at": timestamp(row.last_operation_at),
            "revoked_at": timestamp(row.revoked_at)}


def agent_directory_router(session, current_user):
    router = APIRouter(tags=["agent connections"])

    @router.get("/api/agent-connections")
    def directory(user: User = Depends(current_user), db=Depends(session)):
        now = utc_now()
        query = (select(ProjectMcpToken, WorkspaceProject, Workspace.name).select_from(ProjectMcpToken)
                 .join(UserSession, ProjectMcpToken.session_digest == UserSession.token_hash)
                 .join(WorkspaceProject, ProjectMcpToken.project_id == WorkspaceProject.id)
                 .join(Workspace, Workspace.id == WorkspaceProject.workspace_id)
                 .where(UserSession.user_id == user.id, UserSession.expires_at > now,
                        ProjectMcpToken.revoked_at.is_(None), ProjectMcpToken.expires_at > now,
                        WorkspaceProject.archived_at.is_(None), project_visible(user.id))
                 .order_by(Workspace.name, WorkspaceProject.name, ProjectMcpToken.id))
        return [{**token_info(token), "workspace_id": project.workspace_id, "workspace_name": workspace_name,
                 "project_id": project.id, "project_name": project.name}
                for token, project, workspace_name in db.execute(query)]

    return router


async def read_mcp_message(request):
    if request.query_params or request.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
        raise HTTPException(400, "Use a JSON MCP request without query parameters.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST:
            raise HTTPException(413, "The MCP request exceeded its size limit.")
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid MCP JSON.") from None
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        raise HTTPException(400, "Send a single MCP JSON-RPC message.")
    return payload


def project_mcp_router(auth, sessions, providers, settings):
    router = APIRouter(tags=["project MCP"])
    grants = MCPGrants(settings.mcp_signing_key)

    def authorize(digest, workspace_id, project_id):
        user = auth.user_for_session(digest)
        with sessions() as db:
            return user, authorized_project(db, user.id, workspace_id, project_id)

    def tokens_for(user_id, project_id):
        return select(ProjectMcpToken).join(UserSession).where(
            UserSession.user_id == user_id, ProjectMcpToken.project_id == project_id,
        )

    @router.post("/api/workspaces/{workspace_id}/projects/{project_id}/mcp-credential")
    def credential(workspace_id: UUID, project_id: UUID, request: Request, data: AgentConnectionInput | None = None):
        workspace, project = str(workspace_id), str(project_id)
        digest = auth.session_hash(request)
        user, _ = authorize(digest, workspace, project)
        auth.rate_limit.check(request, "create_project_mcp_token", 10, subject=user.id)
        with sessions.begin() as db:
            lock_workspace(db, workspace)
            bound = authorized_project(db, user.id, workspace, project)
            if project not in providers.configured_projects(db, [bound]):
                raise HTTPException(409, "Project memory is not available yet.")
            session = db.get(UserSession, digest)
            now = utc_now()
            if session is None or as_utc(session.expires_at) <= now:
                raise HTTPException(401, "Sign in to continue.")
            token = f"memora_mcp_{token_urlsafe(32)}"
            row = ProjectMcpToken(id=str(uuid4()), project_id=project, session_digest=digest,
                                  token_digest=sha256(token.encode()).hexdigest(),
                                  agent=data.agent if data else None,
                                  expires_at=min(now + timedelta(seconds=GRANT_SECONDS), as_utc(session.expires_at)))
            db.add(row)
            return {**token_info(row), "token": token}

    @router.get("/api/workspaces/{workspace_id}/projects/{project_id}/mcp-credentials")
    def connections(workspace_id: UUID, project_id: UUID, request: Request):
        user, _ = authorize(auth.session_hash(request), str(workspace_id), str(project_id))
        now = utc_now()
        with sessions() as db:
            owned = tokens_for(user.id, str(project_id)).where(UserSession.expires_at > now)
            active = owned.where(ProjectMcpToken.revoked_at.is_(None), ProjectMcpToken.expires_at > now)
            history = owned.where(ProjectMcpToken.revoked_at.is_not(None) | (ProjectMcpToken.expires_at <= now))
            order = ProjectMcpToken.expires_at.desc()
            return [token_info(row) for query in (active.order_by(order), history.order_by(order).limit(100))
                    for row in db.scalars(query)]

    @router.delete("/api/workspaces/{workspace_id}/projects/{project_id}/mcp-credentials/{token_id}", status_code=204)
    def revoke(workspace_id: UUID, project_id: UUID, token_id: UUID, request: Request):
        user, _ = authorize(auth.session_hash(request), str(workspace_id), str(project_id))
        with sessions.begin() as db:
            row = db.scalar(tokens_for(user.id, str(project_id)).where(ProjectMcpToken.id == str(token_id)))
            if row is None:
                raise HTTPException(404, "Project MCP connection not found.")
            if row.revoked_at is None:
                row.revoked_at = utc_now()

    def forward(workspace, project, request, payload):
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.casefold() != "bearer" or not re.fullmatch(r"memora_mcp_[A-Za-z0-9_-]{43}", token):
            raise HTTPException(401, "A project MCP credential is required.")
        grant_id = sha256(token.encode()).hexdigest()

        def check_access():
            with sessions() as db:
                now = utc_now()
                row = db.execute(select(User.id).select_from(ProjectMcpToken)
                    .join(UserSession, UserSession.token_hash == ProjectMcpToken.session_digest)
                    .join(User, User.id == UserSession.user_id)
                    .join(WorkspaceProject, WorkspaceProject.id == ProjectMcpToken.project_id)
                    .where(ProjectMcpToken.token_digest == grant_id, ProjectMcpToken.revoked_at.is_(None),
                           ProjectMcpToken.expires_at > now, UserSession.expires_at > now, User.status == "active",
                           WorkspaceProject.id == project, WorkspaceProject.workspace_id == workspace)).one_or_none()
                if row is None:
                    raise HTTPException(401, "The project MCP credential expired, was revoked, or belongs to another project.")
                return authorized_project(db, row[0], workspace, project)

        headers = {"Accept": "application/json, text/event-stream"}
        if supplied := request.headers.get("Mcp-Session-Id"):
            session_grant, upstream_session = grants.verify("session", supplied)
            if session_grant != grant_id:
                raise HTTPException(401, "This MCP session belongs to a different project credential.")
            headers["Mcp-Session-Id"] = upstream_session
        if version := request.headers.get("MCP-Protocol-Version"):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
                raise HTTPException(400, "Invalid MCP protocol version.")
            headers["MCP-Protocol-Version"] = version

        client = providers.bind(check_access(), check_access, sessions)
        status, upstream, body = client.mcp(payload, headers)
        if payload.get("method") == "tools/call" and isinstance(payload.get("params"), dict):
            if payload["params"].get("name") in ("remember", "correct", "forget"):
                client.invalidate_memory(redact_sources=True)
        response_headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        media_type = upstream.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if body and media_type not in {"application/json", "text/event-stream"}:
            raise HTTPException(502, "The memory provider returned an unsupported MCP response.")
        if body:
            try:
                body = SENSITIVE.sub("[redacted]", body.decode("utf-8")).encode("utf-8")
            except UnicodeError:
                raise HTTPException(502, "The memory provider returned an unreadable MCP response.") from None
        if upstream_session := upstream.get("Mcp-Session-Id"):
            if not re.fullmatch(r"[\x21-\x7e]{1,128}", upstream_session) or SENSITIVE.search(upstream_session):
                raise HTTPException(502, "The memory provider returned an invalid MCP session identifier.")
            response_headers["Mcp-Session-Id"] = grants.sign("session", [grant_id, upstream_session])
        if status == 200:
            result = response_result(body, media_type, payload.get("id"))
            changes = {}
            if isinstance(result, dict):
                if payload.get("method") == "initialize" and isinstance(result.get("protocolVersion"), str):
                    changes = {"connected_at": utc_now(), "tool_count": None}
                elif payload.get("method") == "tools/list" and isinstance(result.get("tools"), list):
                    if (not isinstance(payload.get("params"), dict) or payload["params"].get("cursor") is None) and not result.get("nextCursor"):
                        changes = {"tool_count": len(result["tools"])}
                elif payload.get("method") == "tools/call" and result.get("isError", False) is False:
                    changes = {"last_operation_at": utc_now()}
            if changes:
                try:
                    with sessions.begin() as db:
                        db.execute(update(ProjectMcpToken).where(ProjectMcpToken.token_digest == grant_id,
                                                                  ProjectMcpToken.revoked_at.is_(None)).values(**changes))
                except SQLAlchemyError:
                    logger.warning("Could not record MCP connection activity.")
        return Response(body, status_code=status, headers=response_headers, media_type=media_type or None)

    @router.get("/api/mcp/{workspace_id}/{project_id}")
    async def mcp_get(workspace_id: UUID, project_id: UUID):
        # Streamable HTTP permits a POST-only endpoint. Answer explicitly so
        # the mounted frontend cannot turn this into a 404.
        return Response(status_code=405, headers={"Allow": "POST"})

    @router.post("/api/mcp/{workspace_id}/{project_id}")
    async def mcp(workspace_id: UUID, project_id: UUID, request: Request):
        payload = await read_mcp_message(request)
        params = payload.get("params")
        if isinstance(params, dict) and isinstance(params.get("arguments"), dict) and "space" in params["arguments"]:
            raise HTTPException(400, "Use the MCP connection's assigned project space.")
        reject_sensitive(payload)
        return await run_in_threadpool(forward, str(workspace_id), str(project_id), request, payload)

    return router
