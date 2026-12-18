import os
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


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    profile: Literal["demo", "service"] = "demo"
    key: SecretStr = SecretStr("")
    space: str = Field(default=DEMO_SPACE, pattern=SPACE_PATTERN)
    database_url: str = Field(default=f"sqlite:///{(ROOT / 'memora.db').as_posix()}", repr=False)
    frontend_origin: str = "http://localhost:5173"
    key_expires_on: date | None = None
    demo_owner_id: UUID | None = None
    dev_invitation_links: bool = False
    web_dist: Path | None = None
    invitation_from: EmailStr | None = None
    resend_api_key: SecretStr = SecretStr("")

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

    @classmethod
    def load(cls):
        file_values = {} if os.environ.get("MEMORA_LOAD_DOTENV") == "0" else dotenv_values(ROOT / ".env")
        env = {**file_values, **os.environ}
        defaults = cls()
        return cls(
            profile=env.get("MEMORA_PROFILE", defaults.profile),
            key=env.get("GENIFFY_API_KEY") or "",
            space=env.get("GENIFFY_SPACE_ID", defaults.space),
            database_url=env.get("DATABASE_URL", defaults.database_url),
            frontend_origin=env.get("FRONTEND_ORIGIN", defaults.frontend_origin),
            key_expires_on=env.get("MEMORA_KEY_EXPIRES_ON") or None,
            demo_owner_id=env.get("MEMORA_DEMO_OWNER_ID") or None,
            dev_invitation_links=env.get("MEMORA_DEV_INVITATION_LINKS", defaults.dev_invitation_links),
            web_dist=env.get("MEMORA_WEB_DIST") or None,
            invitation_from=env.get("MEMORA_INVITATION_FROM") or None,
            resend_api_key=env.get("MEMORA_RESEND_API_KEY") or "",
        )
