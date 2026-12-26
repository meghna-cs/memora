"""Account-owned, explicit-grant MCP gateway. Upstream sessions are private to a single invocation."""
from datetime import timedelta
from hashlib import sha256
import json
import re
from secrets import compare_digest
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from .geniffy import SENSITIVE, reject_sensitive
from .models import (AgentConnection, AgentProjectGrant, Input, User, Workspace, WorkspaceMembership,
                     WorkspaceProject, as_utc, utc_now)
from .project_mcp import MCPGrants, read_mcp_message, response_result, token_info
from .workspace_projects import authorized_project, project_visible
from .workspaces import lock_workspace

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
BASE = "/api/account-agent-connections"
ENDPOINT = "/api/mcp/account"
PROJECT = {"type": "string", "format": "uuid", "description": "MEMORA project ID returned by list_projects."}
MEMORY_TOOLS = {"ask", "briefing", "correct", "fetch", "forget", "remember", "search", "sessions", "skills"}


def tool(name, description, properties, required):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False}}


TOOLS = [
    tool("list_projects", "List authorized workspaces and projects. Choose the exact project ID before using memory.", {}, []),
    tool("list_memory_tools", "Discover native memory tool schemas for this project.",
         {"project_id": PROJECT}, ["project_id"]),
    tool("call_memory_tool", "Run a tool from list_memory_tools with its native arguments. Use remember for decisions, "
         "solved bugs, failed approaches and handoffs, search to find records, and fetch for source details. "
         "Always pass the selected MEMORA project_id separately.",
         {"project_id": PROJECT, "tool": {"type": "string", "enum": sorted(MEMORY_TOOLS)},
          "arguments": {"type": "object"}}, ["project_id", "tool", "arguments"]),
]


class Registration(Input):
    agent: Literal["codex", "claude", "gemini", "cursor", "copilot", "windsurf"]
    token_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def visible_grants(user_id, connection_id=None):
    query = (select(WorkspaceProject, Workspace.name).join(Workspace, Workspace.id == WorkspaceProject.workspace_id)
            .join(AgentProjectGrant, AgentProjectGrant.project_id == WorkspaceProject.id)
            .join(WorkspaceMembership, WorkspaceMembership.id == AgentProjectGrant.membership_id)
            .join(AgentConnection, AgentConnection.id == AgentProjectGrant.connection_id)
            .where(AgentConnection.user_id == user_id, WorkspaceMembership.user_id == user_id,
                   WorkspaceMembership.workspace_id == Workspace.id, WorkspaceProject.archived_at.is_(None),
                   project_visible(user_id)).order_by(Workspace.name, WorkspaceProject.name, WorkspaceProject.id))
    return query if connection_id is None else query.where(AgentProjectGrant.connection_id == connection_id)


def project_info(project, name):
    return {"id": project.id, "name": project.name, "workspace_id": project.workspace_id, "workspace_name": name}


def projects_for(db, user_id, connection_id):
    return [project_info(project, name)
            for project, name in db.execute(visible_grants(user_id, connection_id))]


def content(value):
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}


def upstream_operation(client, method, params):
    headers = {"Accept": "application/json, text/event-stream"}
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": VERSIONS[0], "capabilities": {}, "clientInfo": {"name": "memora", "version": "1"}}}

    def request(message):
        status, response_headers, body = client.mcp(message, headers)
        mime = response_headers.get("Content-Type", "").partition(";")[0].strip().lower()
        result = response_result(body, mime, message["id"]) if status == 200 else None
        if not isinstance(result, dict):
            raise HTTPException(502, "The project provider did not complete the MCP operation.")
        return response_headers, result

    meta, result = request(init)
    version = result.get("protocolVersion")
    if version not in VERSIONS:
        raise HTTPException(502, "Unsupported project provider MCP version.")
    headers["MCP-Protocol-Version"] = version
    if session_id := meta.get("Mcp-Session-Id"):
        if not re.fullmatch(r"[!-~]{1,128}", session_id) or SENSITIVE.search(session_id):
            raise HTTPException(502, "Invalid project provider session.")
        headers["Mcp-Session-Id"] = session_id
    client.mcp({"jsonrpc": "2.0", "method": "notifications/initialized"}, headers)
    if method == "tools/list":
        # Consume provider continuations inside this one authorized session.
        catalog = []
        for request_id in range(2, 18):
            _, page = request({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            if not isinstance(page.get("tools"), list):
                raise HTTPException(502, "Invalid project provider tool list.")
            catalog.extend(item for item in page["tools"] if isinstance(item, dict)
                           and item.get("name") in MEMORY_TOOLS)
            cursor = page.get("nextCursor")
            if not cursor:
                break
            if not isinstance(cursor, str):
                raise HTTPException(502, "Invalid project provider cursor.")
            params = {"cursor": cursor}
        else:
            raise HTTPException(502, "Project tool discovery exceeded the page limit.")
        result = {"tools": catalog}
    else:
        _, result = request({"jsonrpc": "2.0", "id": 2, "method": method, "params": params})
        if params["name"] in {"remember", "correct", "forget"}:
            client.invalidate_memory(redact_sources=True)
    return json.loads(SENSITIVE.sub("[redacted]", json.dumps(result)))


def account_mcp_router(auth, sessions, providers, settings):
    router = APIRouter(tags=["account MCP"])
    signer = MCPGrants(settings.mcp_signing_key)

    def owned(db, user, connection_id):
        row = db.scalar(select(AgentConnection).where(AgentConnection.id == str(connection_id),
                        AgentConnection.user_id == user.id).with_for_update())
        if row is None:
            raise HTTPException(404, "Connection not found.")
        return row

    @router.get(BASE)
    def connections(user=Depends(auth.current_user)):
        with sessions() as db:
            rows = {row.id: {**token_info(row), "projects": []}
                    for row in db.scalars(select(AgentConnection).where(AgentConnection.user_id == user.id)
                                          .order_by(AgentConnection.expires_at.desc(), AgentConnection.id))}
            if rows:
                grants = visible_grants(user.id).add_columns(AgentProjectGrant.connection_id)
                for project, name, identifier in db.execute(grants):
                    if identifier in rows:
                        rows[identifier]["projects"].append(project_info(project, name))
            return list(rows.values())

    @router.post(BASE, status_code=201)
    def create(data: Registration, request: Request, user=Depends(auth.current_user)):
        auth.rate_limit.check(request, "create_account_connection", 10, subject=user.id)
        with sessions.begin() as db:
            # A retried registration of the same random secret identifies the original row.
            identifier = str(uuid5(NAMESPACE_URL, f"memora/account/{user.id}/{data.agent}/{data.token_digest}"))
            row = AgentConnection(id=identifier, user_id=user.id, agent=data.agent, token_digest=data.token_digest,
                                  expires_at=utc_now() + timedelta(days=30))
            try:
                with db.begin_nested():
                    db.add(row)
                    db.flush()
            except IntegrityError:
                row = owned(db, user, identifier)
            return {**token_info(row), "projects": projects_for(db, user.id, row.id)}

    @router.delete(BASE + "/{connection_id}", status_code=204)
    def revoke(connection_id: UUID, user=Depends(auth.current_user)):
        with sessions.begin() as db:
            row = owned(db, user, connection_id)
            if row.revoked_at is None:
                row.revoked_at = utc_now()

    @router.api_route(BASE + "/{connection_id}/projects/{workspace_id}/{project_id}", methods=["PUT", "DELETE"],
                      status_code=204)
    def permission(connection_id: UUID, workspace_id: UUID, project_id: UUID, request: Request,
                   user=Depends(auth.current_user)):
        with sessions.begin() as db:
            workspace, project = str(workspace_id), str(project_id)
            lock_workspace(db, workspace)
            row = owned(db, user, connection_id)
            authorized_project(db, user.id, workspace, project)
            grant = db.get(AgentProjectGrant, (row.id, project))
            if request.method == "DELETE":
                if grant:
                    db.delete(grant)
            elif row.revoked_at or as_utc(row.expires_at) <= utc_now():
                raise HTTPException(409, "Connection is inactive.")
            elif grant is None:
                member = db.scalar(select(WorkspaceMembership.id).where(
                    WorkspaceMembership.workspace_id == workspace, WorkspaceMembership.user_id == user.id))
                db.add(AgentProjectGrant(connection_id=row.id, project_id=project, membership_id=member))

    def dispatch(message, request):
        bearer = re.fullmatch(r"Bearer memora_account_([a-f0-9-]{36})\.([a-f0-9]{64})",
                              request.headers.get("Authorization", ""), re.I)
        if not bearer:
            raise HTTPException(401, "Account MCP credential required.")
        try:
            connection_id = str(UUID(bearer[1]))
        except ValueError:
            raise HTTPException(401, "Invalid credential.") from None
        digest = sha256(bearer[2].encode()).hexdigest()

        def authenticate(db):
            row = db.scalar(select(AgentConnection).join(User).where(AgentConnection.id == connection_id,
                AgentConnection.revoked_at.is_(None), AgentConnection.expires_at > utc_now(), User.status == "active"))
            if row is None or not compare_digest(row.token_digest, digest):
                raise HTTPException(401, "Invalid or inactive account connection.")
            return row.user_id

        with sessions() as db:
            authenticate(db)
        method, params, rpc_id = message.get("method"), message.get("params", {}), message.get("id")

        def error(code, detail):
            return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": detail}}

        if not isinstance(method, str) or not isinstance(params, dict) or (
                "id" in message and type(rpc_id) not in (str, int)):
            return error(-32600, "Invalid JSON-RPC request.")
        headers = {}
        changes = {}
        if method == "initialize" and rpc_id is not None:
            version = params.get("protocolVersion")
            if not isinstance(version, str):
                return error(-32602, "Supply protocolVersion.")
            if version not in VERSIONS:
                version = VERSIONS[0]
            headers["Mcp-Session-Id"] = signer.sign("account-session", [connection_id, version, str(uuid4())])
            result = {"protocolVersion": version, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "memora", "version": "1"},
                      "instructions": "Call list_projects first. Match the requested workspace and project. If ambiguous, "
                                      "ask the user to choose before writing. Use list_memory_tools for that project, "
                                      "then call_memory_tool with its project_id on every operation. Never supply space."}
            changes = {"connected_at": utc_now(), "tool_count": None}
        else:
            identity, version, _ = signer.verify("account-session", request.headers.get("Mcp-Session-Id", ""))
            if identity != connection_id:
                raise HTTPException(401, "Session belongs to another account connection.")
            if request.headers.get("MCP-Protocol-Version", version) != version:
                raise HTTPException(400, "Session protocol version mismatch.")
            if rpc_id is None:
                return Response(status_code=202) if method.startswith("notifications/") else error(-32600, "Missing id.")
            if method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
                changes = {"tool_count": len(TOOLS)}
            elif method == "tools/call":
                args = params.get("arguments", {})
                name = params.get("name")
                if not isinstance(args, dict):
                    return error(-32602, "Expected tool arguments.")
                if name == "list_projects" and not args:
                    with sessions() as db:
                        result = content(projects_for(db, authenticate(db), connection_id))
                elif name in ("list_memory_tools", "call_memory_tool"):
                    try:
                        project_id = str(UUID(str(args.get("project_id"))))
                    except ValueError:
                        return error(-32602, "Supply a valid project_id from list_projects.")

                    def authorize():
                        with sessions() as db:
                            user = authenticate(db)
                            row = db.execute(visible_grants(user, connection_id).where(
                                WorkspaceProject.id == project_id)).first()
                            if row is None:
                                raise HTTPException(403, "Project access denied.")
                            return row[0]

                    client = providers.bind(authorize(), authorize, sessions)
                    if name == "list_memory_tools":
                        if args.keys() != {"project_id"}:
                            return error(-32602, "Invalid tool discovery arguments.")
                        native = upstream_operation(client, "tools/list", {})
                        result = content(native)
                    else:
                        arguments = args.get("arguments")
                        native_name = args.get("tool")
                        if (args.keys() != {"project_id", "arguments", "tool"} or not isinstance(native_name, str)
                                or native_name not in MEMORY_TOOLS or not isinstance(arguments, dict) or "space" in arguments):
                            return error(-32602, "Use a discovered memory tool and its project-scoped arguments.")
                        result = upstream_operation(client, "tools/call", {"name": native_name, "arguments": arguments})
                    authorize()
                else:
                    return error(-32602, "Unknown tool or invalid arguments.")
                if not result.get("isError"):
                    changes = {"last_operation_at": utc_now()}
            else:
                return error(-32601, "Unsupported MCP method.")
        with sessions.begin() as db:
            authenticate(db)
            if changes:
                recorded = db.execute(update(AgentConnection).where(
                    AgentConnection.id == connection_id, AgentConnection.revoked_at.is_(None),
                    AgentConnection.expires_at > utc_now()).values(**changes))
                if not recorded.rowcount:
                    raise HTTPException(401, "Inactive account connection.")
        return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": result}, headers=headers)

    @router.get(ENDPOINT)
    def get():
        return Response(status_code=405, headers={"Allow": "POST"})

    @router.post(ENDPOINT)
    async def account_mcp(request: Request):
        message = await read_mcp_message(request)
        reject_sensitive(message)
        return await run_in_threadpool(dispatch, message, request)

    return router
