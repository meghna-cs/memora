from threading import Lock
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy import select

from .geniffy import Geniffy
from .models import Project, ProjectCredential, WorkspaceProject, as_utc, utc_now
from .project_provisioning import PendingGeniffyProvisioner
from .provider_secrets import SecretStore
from .workspaces import member_workspace


class ProjectMemory(NamedTuple):
    project: Project
    client: Geniffy


class ProjectProviders:
    """Resolve provider clients from the stored project mapping, never from request input."""

    def __init__(self, *clients: Geniffy, diagnostic: Geniffy | None = None):
        self._clients = {client.space: client for client in clients}
        if len(self._clients) != len(clients):
            raise ValueError("A Geniffy space may have only one configured adapter in this resolver.")
        if diagnostic is not None and self._clients.get(diagnostic.space) is not diagnostic:
            raise ValueError("The diagnostic adapter must be registered with the project resolver.")
        self.diagnostic = diagnostic

    def for_project(self, project: Project) -> Geniffy | None:
        return self._clients.get(project.space)

    def close(self):
        for client in self._clients.values():
            client.close()


class WorkspaceProviders:
    """Resolve only workspace-bound credentials after session identity was validated."""

    def __init__(self, secrets: SecretStore, *, transport=None):
        self.secrets = secrets
        self.transport = transport
        self._clients: dict[str, tuple[tuple, Geniffy]] = {}
        self._lock = Lock()

    def for_project(self, db, user, workspace_id, project_id):
        workspace, _ = member_workspace(db, user.id, workspace_id)
        with self._lock:
            row = db.execute(select(WorkspaceProject, ProjectCredential).outerjoin(
                ProjectCredential, (ProjectCredential.project_id == WorkspaceProject.id)
                & (ProjectCredential.space == WorkspaceProject.provider_space) & (ProjectCredential.status == "active"),
            ).where(WorkspaceProject.workspace_id == workspace.id, WorkspaceProject.id == str(project_id),
                    WorkspaceProject.archived_at.is_(None)).execution_options(populate_existing=True)).one_or_none()
            if row is None:
                raise HTTPException(404, "Workspace project not found.")
            project, credential = row
            now = utc_now()
            if (credential is None or credential.provider != "geniffy"
                    or credential.confirmed_expiry and as_utc(credential.confirmed_expiry) <= now
                    or credential.requested_expiry and as_utc(credential.requested_expiry) <= now):
                self._evict(project.id)
                raise HTTPException(409, "No verified provider credential is available for this project.")
            identity = (workspace.id, project.provider_space, credential.version, credential.secret_ref)
            existing = self._clients.get(project.id)
            if existing is not None and existing[0] == identity:
                return existing[1]
            self._evict(project.id)
            secret = self.secrets.get(credential.secret_ref)
            if secret is None or not secret.get_secret_value():
                raise HTTPException(503, "The project credential is unavailable.")
            adapter = Geniffy(secret.get_secret_value(), project.provider_space, self.transport, strict_space=True,
                              on_auth_failure=lambda client: self.evict(project.id, expected=client))
            self._clients[project.id] = (identity, adapter)
            return adapter

    def _evict(self, project_id, expected=None):
        current = self._clients.get(project_id)
        if current is not None and (expected is None or current[1] is expected):
            del self._clients[project_id]
            current[1].close()

    def evict(self, project_id, *, expected=None):
        with self._lock:
            self._evict(project_id, expected)

    def close(self):
        with self._lock:
            for project_id in list(self._clients):
                self._evict(project_id)


class AuthorizedMemoryClient:
    """Attach the current request's authorization check to a shared project client."""

    def __init__(self, client, authorize):
        self._client = client
        self._authorize = authorize
        self.submission_lock = client.submission_lock
        self.invalidate_memory = client.invalidate_memory

    def read(self, path, *, params=None, ttl=15):
        return self._client.read(path, params=params, ttl=ttl, authorize=self._authorize)

    def request(self, method, path, *, params=None, body=None):
        return self._client.request(method, path, params=params, body=body, authorize=self._authorize)


class HackathonProviders:
    """Local-only provider clients bound to independently restricted project keys."""

    def __init__(self, project_keys, *, transport=None):
        reservations = PendingGeniffyProvisioner()
        self._clients = {
            str(identifier): Geniffy(key.get_secret_value(), reservations.reserve(identifier).space,
                                     transport, strict_space=True)
            for identifier, key in project_keys.items()
        }

    def configured_for(self, project_id):
        return str(project_id) in self._clients

    def for_project(self, project, authorize):
        client = self._clients.get(project.id)
        if client is None:
            raise HTTPException(409, "Project memory needs a restricted Geniffy credential.")
        if client.space != project.provider_space:
            raise HTTPException(409, "Project memory space does not match its reservation.")
        client.verify(authorize=authorize)
        return AuthorizedMemoryClient(client, authorize)

    def close(self):
        for client in self._clients.values():
            client.close()
