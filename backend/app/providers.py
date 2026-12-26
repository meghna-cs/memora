from threading import Lock
from typing import NamedTuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from .geniffy import Geniffy
from .models import Project, ProjectCredential, as_utc, utc_now
from .project_provisioning import PendingGeniffyProvisioner
from .provider_secrets import SecretStore, SecretStoreError
from .workspace_projects import authorized_project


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

    @staticmethod
    def _active(project, credential, *, require_expiry=False):
        now = utc_now()
        return (credential is not None and credential.provider == "geniffy"
                and credential.space == project.provider_space
                and project.provider_space == PendingGeniffyProvisioner().reserve(UUID(project.id)).space
                and (not require_expiry or credential.requested_expiry is not None or credential.confirmed_expiry is not None)
                and all(expiry is None or as_utc(expiry) > now
                        for expiry in (credential.requested_expiry, credential.confirmed_expiry)))

    def configured_projects(self, db, projects):
        active = {project.id: project for project in projects if project.archived_at is None}
        if not active:
            return set()
        credentials = db.scalars(select(ProjectCredential).where(
            ProjectCredential.project_id.in_(active), ProjectCredential.status == "active",
        ))
        configured = set()
        for credential in credentials:
            if self.configuration(active[credential.project_id], credential) == "ready":
                configured.add(credential.project_id)
        return configured

    def configuration(self, project, credential):
        if credential is None:
            return "credential_missing"
        if (credential.provider != "geniffy" or credential.space != project.provider_space
                or project.provider_space != PendingGeniffyProvisioner().reserve(UUID(project.id)).space):
            return "space_mismatch"
        if credential.requested_expiry is None and credential.confirmed_expiry is None:
            return "expiry_missing"
        if not self._active(project, credential, require_expiry=True):
            return "credential_expired"
        try:
            return "ready" if self.secrets.get(credential.secret_ref) else "secret_missing"
        except SecretStoreError:
            return "secret_unreadable"

    def project_configuration(self, db, project):
        credential = db.scalar(select(ProjectCredential).where(
            ProjectCredential.project_id == project.id, ProjectCredential.status == "active",
        ))
        return self.configuration(project, credential)

    def for_project(self, db, user, workspace_id, project_id):
        project = authorized_project(db, user.id, workspace_id, project_id)
        return self._client(project, self._credential(db, project))

    def _credential(self, db, project, *, require_expiry=False):
        credential = db.scalar(select(ProjectCredential).where(
            ProjectCredential.project_id == project.id, ProjectCredential.status == "active",
        ).execution_options(populate_existing=True))
        if not self._active(project, credential, require_expiry=require_expiry):
            self.evict(project.id)
            raise HTTPException(409, "No verified provider credential is available for this project.")
        return credential

    @staticmethod
    def _identity(credential):
        return credential.id, credential.space, credential.version, credential.secret_ref

    def bind(self, project, authorize, sessions):
        with sessions() as db:
            credential = self._credential(db, project, require_expiry=True)
        identity = self._identity(credential)

        def authorize_credential():
            bound = authorize()
            with sessions() as db:
                current = self._credential(db, bound, require_expiry=True)
                if self._identity(current) != identity:
                    raise HTTPException(409, "The project credential changed. Retry the request.")

        authorize_credential()
        client = self._client(project, credential)
        client.verify(authorize=authorize_credential)
        return AuthorizedMemoryClient(client, authorize_credential)

    def _client(self, project, credential):
        with self._lock:
            try:
                secret = self.secrets.get(credential.secret_ref)
            except SecretStoreError:
                secret = None
            if secret is None or not secret.get_secret_value():
                self._evict(project.id)
                raise HTTPException(503, "The project credential is unavailable.")
            identity = self._identity(credential)
            existing = self._clients.get(project.id)
            if existing is not None and existing[0] == identity:
                return existing[1]
            self._evict(project.id)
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
        value = self._client.read(path, params=params, ttl=ttl, authorize=self._authorize)
        self._authorize()
        return value

    def cached(self, key, ttl, builder):
        self._authorize()
        value = self._client.cached(key, ttl, builder)
        self._authorize()
        return value

    def request(self, method, path, *, params=None, body=None):
        value = self._client.request(method, path, params=params, body=body, authorize=self._authorize)
        self._authorize()
        return value

    def mcp(self, payload, headers):
        self._authorize()
        value = self._client.mcp(payload, headers)
        self._authorize()
        return value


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

    def configured_projects(self, _db, projects):
        return {project.id for project in projects if project.archived_at is None and self.configured_for(project.id)}

    def bind(self, project, authorize, _sessions):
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
