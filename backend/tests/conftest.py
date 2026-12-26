import os
from contextlib import contextmanager
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

# These tests use explicit settings or process-only defaults.
os.environ["MEMORA_LOAD_DOTENV"] = "0"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["GENIFFY_API_KEY"] = ""


@pytest.fixture
def demo_client():
    from backend.app.main import create_app

    @contextmanager
    def signed_in(settings, **options):
        owner_id = UUID("59509c10-8dc2-4af7-87d4-da7e038f2ba9")
        settings = settings.model_copy(update={"demo_owner_id": owner_id})
        credentials = {"email": "operator@example.com", "password": "demo-owner-test-password"}
        with TestClient(create_app(settings, **options), headers={"Origin": settings.frontend_origin}) as client:
            with patch("backend.app.auth.uuid4", return_value=owner_id):
                assert client.post("/api/auth/register", json=credentials).status_code == 202
            assert client.post("/api/auth/login", json=credentials).status_code == 200
            yield client

    return signed_in
