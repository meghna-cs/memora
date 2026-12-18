"""Isolated FastAPI app for browser integration tests. No Geniffy adapter can make requests."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx
from argon2 import PasswordHasher
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.database import create_database_engine, initialize_database
from backend.app.main import create_app
from backend.app.models import User

directory = TemporaryDirectory(prefix="memora-browser-")
settings = Settings(
    database_url=f"sqlite:///{(Path(directory.name) / 'browser.db').as_posix()}",
    frontend_origin=os.environ["FRONTEND_ORIGIN"],
    dev_invitation_links=True,
    demo_owner_id=UUID("59509c10-8dc2-4af7-87d4-da7e038f2ba9"),
)
engine = create_database_engine(settings.database_url)
initialize_database(engine, demo_space=settings.space)
with Session(engine) as db:
    db.add(User(id=str(settings.demo_owner_id), email="demo-owner@example.com",
                password_hash=PasswordHasher().hash("browser-test-owner-password")))
    db.commit()
engine.dispose()


def unexpected_provider_request(_request):
    raise AssertionError("Browser authentication tests must not contact Geniffy")


app = create_app(settings, transport=httpx.MockTransport(unexpected_provider_request))
