import json
import os
import re
import stat
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator, model_validator
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


ROOT = Path(__file__).resolve().parents[2]
SPACE_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$"
PROJECT_PATTERN = r"^[a-z0-9][a-z0-9-]{0,47}$"
DEMO_SPACE = "team_nova"
DEMO_PROJECT_ID = "memora"
DEMO_PROJECT_NAME = "MEMORA"
GENIFFY_KEY_PATTERN = r"gnf_live_[A-Za-z0-9_-]{1,240}"
HACKATHON_ROOT = "MEMORA-hackathon-mvp"
HACKATHON_DATABASE = "workspace.sqlite3"


def hackathon_database_path() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if not local or not Path(local).is_absolute():
        raise ValueError("Set LOCALAPPDATA for the isolated hackathon database.")
    root = Path(local).resolve() / HACKATHON_ROOT
    database = root / HACKATHON_DATABASE
    for path in (root, database, *(root / (HACKATHON_DATABASE + suffix) for suffix in ("-wal", "-shm", "-journal"))):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (path.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or path == root and not stat.S_ISDIR(info.st_mode)
                or path != root and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)):
            raise ValueError("Hackathon database paths must be regular, unlinked local paths.")
    return database


def load_hackathon_keys(raw: str) -> dict[UUID, SecretStr]:
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    try:
        values = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(values, dict) or len(values) not in {0, 2}:
            raise ValueError
        result = {}
        for project, key in values.items():
            identifier = UUID(project)
            if str(identifier) != project or not isinstance(key, str) or not re.fullmatch(GENIFFY_KEY_PATTERN, key):
                raise ValueError
            result[identifier] = SecretStr(key)
        if len(set(values.values())) != len(values):
            raise ValueError
        return result
    except (ValueError, TypeError):
        raise ValueError("Configure two distinct Geniffy keys keyed by canonical project UUIDs.") from None


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    profile: Literal["demo", "service"] = "demo"
    key: SecretStr = SecretStr("")
    space: str = Field(default=DEMO_SPACE, pattern=SPACE_PATTERN)
    database_url: str = Field(default=f"sqlite:///{(ROOT / 'memora.db').as_posix()}", repr=False)
    signup_key: SecretStr = SecretStr("")
    public_signup_enabled: bool = False
    max_projects_per_account: int = Field(default=3, ge=1)
    max_projects_total: int = Field(default=50, ge=1)
    project_creation_enabled: bool = True
    frontend_origin: str = "http://localhost:5173"
    key_expires_on: date | None = None
    demo_owner_id: UUID | None = None
    dev_invitation_links: bool = False
    web_dist: Path | None = None
    invitation_from: EmailStr | None = None
    resend_api_key: SecretStr = SecretStr("")
    hackathon_demo: bool = False
    hackathon_project_keys: dict[UUID, SecretStr] = Field(default_factory=dict, repr=False, exclude=True)
    workspace_memory_store: Literal["", "render-env", "vault", "postgres-encrypted"] = ""
    managed_geniffy_binding: UUID | None = None
    mcp_signing_key: SecretStr = SecretStr("")
    project_store_key: SecretStr = SecretStr("")
    vault_address: str = ""
    vault_mount: str = ""
    vault_runtime_token: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def validate_hackathon_demo(self):
        if not self.hackathon_demo:
            if self.hackathon_project_keys:
                raise ValueError("Hackathon keys require the isolated hackathon mode.")
            return self
        if (self.profile != "service" or self.web_dist is not None or self.key.get_secret_value()
                or self.demo_owner_id is not None or self.invitation_from is not None
                or urlsplit(self.frontend_origin).hostname not in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Hackathon mode requires a local service without legacy demo or email credentials.")
        try:
            url = make_url(self.database_url)
            expected = hackathon_database_path()
        except (ArgumentError, OSError, ValueError):
            raise ValueError("Set DATABASE_URL to the dedicated hackathon SQLite file.") from None
        if (url.drivername != "sqlite" or url.host is not None or url.query or not url.database
                or Path(url.database) != expected):
            raise ValueError("Set DATABASE_URL to the dedicated hackathon SQLite file.")
        keys = [key.get_secret_value() for key in self.hackathon_project_keys.values()]
        if (len(keys) not in {0, 2} or len(set(keys)) != len(keys)
                or any(not re.fullmatch(GENIFFY_KEY_PATTERN, key) for key in keys)):
            raise ValueError("Hackathon mode requires two distinct restricted keys when enabling project memory.")
        return self

    @model_validator(mode="after")
    def validate_invitation_sender(self):
        key = self.resend_api_key.get_secret_value()
        if (bool(self.invitation_from) != bool(key)
                or key and (not key.isascii() or not all(char.isalnum() or char in "_-" for char in key))
                or key and (self.profile != "service" or not self.frontend_origin.startswith("https://"))):
            raise ValueError("Invitation email requires a valid sending key and sender in an HTTPS service profile.")
        return self

    @model_validator(mode="after")
    def validate_hosted_service(self):
        if self.managed_geniffy_binding is not None and self.workspace_memory_store != "postgres-encrypted":
            raise ValueError("Managed Geniffy enrollment requires hosted PostgreSQL encrypted project storage.")
        if self.workspace_memory_store and (self.web_dist is None or self.hackathon_demo):
            raise ValueError("Render workspace memory requires the hosted service configuration.")
        if self.mcp_signing_key.get_secret_value() and (not self.workspace_memory_store or
                not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", self.mcp_signing_key.get_secret_value())):
            raise ValueError("Project MCP requires hosted workspace memory and a random signing key.")
        if self.web_dist is None:
            return self
        try:
            url = make_url(self.database_url)
            verified_postgres = (url.get_backend_name() in {"postgres", "postgresql"} and url.host and url.database
                                 and url.query.get("sslmode") == "verify-full")
        except (ArgumentError, ValueError):
            verified_postgres = False
        if self.profile != "service" or not self.frontend_origin.startswith("https://") or not verified_postgres:
            raise ValueError("A hosted service requires the service profile, an HTTPS origin, and PostgreSQL with sslmode=verify-full.")
        if self.key.get_secret_value() or self.demo_owner_id is not None:
            raise ValueError("Demo credentials and ownership cannot be configured for the hosted service.")
        return self

    @model_validator(mode="after")
    def validate_development_links(self):
        origin = urlsplit(self.frontend_origin)
        if self.dev_invitation_links and (self.profile != "demo" or origin.scheme != "http"
                                         or origin.hostname not in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Development invitation links require the demo profile and an HTTP loopback origin.")
        return self

    @field_validator("frontend_origin")
    @classmethod
    def validate_origin(cls, value):
        origin = urlsplit(value)
        if (origin.scheme not in {"http", "https"} or not origin.hostname or origin.username is not None
                or origin.path or origin.query or origin.fragment):
            raise ValueError("FRONTEND_ORIGIN must be an HTTP(S) origin without a path or credentials.")
        _ = origin.port  # Validates the port when one is supplied.
        if origin.scheme == "http" and origin.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("FRONTEND_ORIGIN must use HTTPS outside loopback.")
        return value

    @field_validator("signup_key")
    @classmethod
    def validate_signup_key(cls, value):
        key = value.get_secret_value()
        if key and not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", key):
            raise ValueError("Use a dedicated random base64url signup key.")
        return value

    @classmethod
    def load(cls):
        hackathon = os.environ.get("MEMORA_HACKATHON_DEMO") == "1"
        memory_store = os.environ.get("MEMORA_WORKSPACE_MEMORY_STORE", "")
        raw_keys = os.environ.get("MEMORA_HACKATHON_PROJECT_KEYS_JSON")
        if (hackathon or memory_store) and os.environ.get("MEMORA_LOAD_DOTENV") != "0":
            raise ValueError("Set MEMORA_LOAD_DOTENV=0 before enabling workspace memory.")
        if raw_keys is not None and not hackathon:
            raise ValueError("Hackathon keys require the isolated hackathon mode.")
        file_values = {} if os.environ.get("MEMORA_LOAD_DOTENV") == "0" else dotenv_values(ROOT / ".env")
        if {"GENIFFY_MASTER_API_KEY", "MEMORA_GENIFFY_OPERATOR_KEY"} & file_values.keys():
            raise ValueError("Worker provisioning credentials must not be present in web dotenv configuration.")
        env = {**file_values, **os.environ}
        defaults = cls()
        return cls(
            profile=env.get("MEMORA_PROFILE", defaults.profile),
            key=env.get("GENIFFY_API_KEY") or "",
            space=env.get("GENIFFY_SPACE_ID", defaults.space),
            database_url=env.get("DATABASE_URL", defaults.database_url),
            signup_key=env.get("MEMORA_SIGNUP_KEY", ""),
            public_signup_enabled=env.get("MEMORA_PUBLIC_SIGNUP_ENABLED", defaults.public_signup_enabled),
            max_projects_per_account=env.get("MEMORA_MAX_PROJECTS_PER_ACCOUNT", defaults.max_projects_per_account),
            max_projects_total=env.get("MEMORA_MAX_PROJECTS_TOTAL", defaults.max_projects_total),
            project_creation_enabled=env.get("MEMORA_PROJECT_CREATION_ENABLED", defaults.project_creation_enabled),
            frontend_origin=env.get("FRONTEND_ORIGIN", defaults.frontend_origin),
            key_expires_on=env.get("MEMORA_KEY_EXPIRES_ON") or None,
            demo_owner_id=env.get("MEMORA_DEMO_OWNER_ID") or None,
            dev_invitation_links=env.get("MEMORA_DEV_INVITATION_LINKS", defaults.dev_invitation_links),
            web_dist=env.get("MEMORA_WEB_DIST") or None,
            invitation_from=env.get("MEMORA_INVITATION_FROM") or None,
            resend_api_key=env.get("MEMORA_RESEND_API_KEY") or "",
            hackathon_demo=hackathon,
            hackathon_project_keys=load_hackathon_keys(raw_keys) if raw_keys is not None else {},
            workspace_memory_store=memory_store,
            managed_geniffy_binding=os.environ.get("MEMORA_MANAGED_GENIFFY_BINDING"),
            mcp_signing_key=env.get("MEMORA_MCP_SIGNING_KEY", ""),
            project_store_key=env.get("MEMORA_PROJECT_STORE_KEY", ""),
            vault_address=env.get("MEMORA_VAULT_ADDR", ""),
            vault_mount=env.get("MEMORA_VAULT_MOUNT", ""),
            vault_runtime_token=env.get("MEMORA_VAULT_RUNTIME_TOKEN", ""),
        )
