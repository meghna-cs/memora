"""Membership-checked access to a project's native Geniffy MCP connection."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import timedelta
from hashlib import sha256
import hmac
import json
import re
from secrets import token_urlsafe
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import and_, delete, select, text, update
from starlette.concurrency import run_in_threadpool

from .geniffy import SENSITIVE, mcp_json_messages, mcp_reply, mcp_sse_frames, mcp_sse_messages, reject_sensitive
from .models import ProjectMcpToken, User, UserSession, WorkspaceMembership, WorkspaceProject, as_utc, utc_now
from .workspaces import lock_workspace


GRANT_SECONDS = 8 * 60 * 60
MAX_REQUEST = 256_000


def invalidate_restored_access(connection):
    """Purge restored authentication state in the caller's offline recovery transaction."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL search_path = pg_catalog, public, pg_temp"))
        connection.execute(text("LOCK TABLE public.user_session, public.project_mcp_token IN SHARE ROW EXCLUSIVE MODE"))
    tokens = connection.execute(delete(ProjectMcpToken)).rowcount
    sessions = connection.execute(delete(UserSession)).rowcount
    if (connection.scalar(select(UserSession.token_hash).limit(1)) is not None
            or connection.scalar(select(ProjectMcpToken.id).limit(1)) is not None):
        raise RuntimeError("Restored authentication records remain.")
    return sessions, tokens


def initialized(body, media_type, request_id):
    if not body or type(request_id) not in (int, str):
        return False
    messages = (mcp_json_messages(body) if media_type == "application/json" else
                (message for frame in mcp_sse_frames((body,)) for message in mcp_sse_messages(frame)))
    reply = mcp_reply(messages, request_id)
    result = reply.get("result") if reply else None
    return isinstance(result, dict) and "protocolVersion" in result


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


def project_mcp_router(auth, sessions, providers, settings):
    router = APIRouter(tags=["project MCP"])
    grants = MCPGrants(settings.mcp_signing_key)

    def authorized_project(db, user_id, workspace_id, project_id):
        project = db.scalar(select(WorkspaceProject).join(
            WorkspaceMembership, WorkspaceMembership.workspace_id == WorkspaceProject.workspace_id,
        ).where(WorkspaceMembership.user_id == user_id, WorkspaceProject.workspace_id == workspace_id,
                WorkspaceProject.id == project_id, WorkspaceProject.archived_at.is_(None)))
        if project is None:
            raise HTTPException(404, "Workspace project not found.")
        return project

    def authorize(digest, workspace_id, project_id):
        user = auth.user_for_session(digest)
        with sessions() as db:
            return user, authorized_project(db, user.id, workspace_id, project_id)

    def tokens_for(user_id, project_id):
        return select(ProjectMcpToken).join(UserSession).where(
            UserSession.user_id == user_id, ProjectMcpToken.project_id == project_id,
        )

    def token_info(row):
        return {"id": row.id, "expires_at": int(as_utc(row.expires_at).timestamp()),
                "connected_at": int(as_utc(row.connected_at).timestamp()) if row.connected_at else None}

    @router.post("/api/workspaces/{workspace_id}/projects/{project_id}/mcp-credential")
    def credential(workspace_id: UUID, project_id: UUID, request: Request):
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
                                  expires_at=min(now + timedelta(seconds=GRANT_SECONDS), as_utc(session.expires_at)))
            db.add(row)
            return {**token_info(row), "token": token}

    @router.get("/api/workspaces/{workspace_id}/projects/{project_id}/mcp-credentials")
    def connections(workspace_id: UUID, project_id: UUID, request: Request):
        user, _ = authorize(auth.session_hash(request), str(workspace_id), str(project_id))
        with sessions() as db:
            return [token_info(row) for row in db.scalars(tokens_for(user.id, str(project_id)).where(
                ProjectMcpToken.revoked_at.is_(None), ProjectMcpToken.expires_at > utc_now(),
                UserSession.expires_at > utc_now(),
            ).order_by(ProjectMcpToken.expires_at.desc()))]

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
                row = db.execute(select(WorkspaceProject, WorkspaceMembership.id).select_from(ProjectMcpToken)
                    .join(UserSession, UserSession.token_hash == ProjectMcpToken.session_digest)
                    .join(User, User.id == UserSession.user_id)
                    .join(WorkspaceProject, WorkspaceProject.id == ProjectMcpToken.project_id)
                    .outerjoin(WorkspaceMembership, and_(WorkspaceMembership.workspace_id == WorkspaceProject.workspace_id,
                                                       WorkspaceMembership.user_id == User.id))
                    .where(ProjectMcpToken.token_digest == grant_id, ProjectMcpToken.revoked_at.is_(None),
                           ProjectMcpToken.expires_at > now, UserSession.expires_at > now, User.status == "active",
                           WorkspaceProject.id == project, WorkspaceProject.workspace_id == workspace)).one_or_none()
                if row is None:
                    raise HTTPException(401, "The project MCP credential expired, was revoked, or belongs to another project.")
                bound, membership = row
                if membership is None or bound.archived_at is not None:
                    raise HTTPException(404, "Workspace project not found.")
                return bound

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
        if payload.get("method") == "initialize" and status == 200 and initialized(body, media_type, payload.get("id")):
            with sessions.begin() as db:
                db.execute(update(ProjectMcpToken).where(ProjectMcpToken.token_digest == grant_id,
                                                          ProjectMcpToken.revoked_at.is_(None))
                           .values(connected_at=utc_now()))
        return Response(body, status_code=status, headers=response_headers, media_type=media_type or None)

    @router.post("/api/mcp/{workspace_id}/{project_id}")
    async def mcp(workspace_id: UUID, project_id: UUID, request: Request):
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
        params = payload.get("params")
        if isinstance(params, dict) and isinstance(params.get("arguments"), dict) and "space" in params["arguments"]:
            raise HTTPException(400, "Use the MCP connection's assigned project space.")
        reject_sensitive(payload)
        return await run_in_threadpool(forward, str(workspace_id), str(project_id), request, payload)

    return router
