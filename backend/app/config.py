import os
from datetime import date
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr


ROOT = Path(__file__).resolve().parents[2]
SPACE_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$"
PROJECT_PATTERN = r"^[a-z0-9][a-z0-9-]{0,47}$"


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    key: SecretStr = SecretStr("")
    space: str = Field(default="team_nova", pattern=SPACE_PATTERN)
    database_url: str = f"sqlite:///{(ROOT / 'memora.db').as_posix()}"
    frontend_origin: str = "http://localhost:5173"
    key_expires_on: date | None = None

    @classmethod
    def load(cls):
        env = {**dotenv_values(ROOT / ".env"), **os.environ}
        defaults = cls()
        return cls(
            key=env.get("GENIFFY_API_KEY") or "",
            space=env.get("GENIFFY_SPACE_ID", defaults.space),
            database_url=env.get("DATABASE_URL", defaults.database_url),
            frontend_origin=env.get("FRONTEND_ORIGIN", defaults.frontend_origin),
            key_expires_on=env.get("MEMORA_KEY_EXPIRES_ON") or None,
        )
