import hashlib
from datetime import timedelta
from uuid import UUID

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.database import create_database_engine, initialize_database
from backend.app.main import create_app
from backend.app.models import User, UserSession, utc_now

ORIGIN = "https://memora.example.com"
COOKIE = "__Host-memora_session"
CREDENTIALS = {"email": "Member@Example.com", "password": "example-test-password"}


@pytest.fixture
def identity_client(tmp_path):
    url = f"sqlite:///{(tmp_path / 'identity.db').as_posix()}"
    engine = create_database_engine(url)
    initialize_database(engine, demo_space="team_nova")
    try:
        settings = Settings(database_url=url, frontend_origin=ORIGIN)
        with TestClient(create_app(settings), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            yield client, engine
    finally:
        engine.dispose()


def test_registration_duplicate_and_session_lifecycle(identity_client):
    client, engine = identity_client
    registered = client.post("/api/auth/register", json=CREDENTIALS)
    duplicate = client.post("/api/auth/register", json={"email": "member@example.com", "password": "another-test-password"})
    assert registered.status_code == duplicate.status_code == 202
    assert registered.json() == duplicate.json()
    assert "set-cookie" not in registered.headers and "set-cookie" not in duplicate.headers
    with Session(engine) as db:
        user = db.scalars(select(User)).one()
        assert user.email == "member@example.com"
        assert user.password_hash.startswith("$argon2id$") and CREDENTIALS["password"] not in user.password_hash
    wrong = client.post("/api/auth/login", json={**CREDENTIALS, "password": "another-test-password"})
    unknown = client.post("/api/auth/login", json={**CREDENTIALS, "email": "unknown@example.com"})
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()

    signed_in = client.post("/api/auth/login", json=CREDENTIALS)
    assert signed_in.status_code == 200
    assert set(signed_in.json()) == {"id", "email", "demo_access"}
    assert UUID(signed_in.json()["id"]) and signed_in.json()["demo_access"] is False
    assert signed_in.headers["cache-control"] == "no-store"
    cookie_header = signed_in.headers["set-cookie"]
    assert all(value in cookie_header for value in (COOKIE, "HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=43200"))
    assert "Domain=" not in cookie_header
    token = signed_in.cookies[COOKIE]
    with Session(engine) as db:
        stored = db.scalars(select(UserSession)).one()
        assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest() and stored.token_hash != token
    assert client.get("/api/auth/me").json() == signed_in.json()
    assert client.get("/api/projects").status_code == 403

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 204 and "Max-Age=0" in logout.headers["set-cookie"]
    client.cookies.set(COOKIE, token)
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("legacy", [False, True])
def test_login_rehashes_only_older_password_parameters(identity_client, legacy):
    client, engine = identity_client
    assert client.post("/api/auth/register", json=CREDENTIALS).status_code == 202
    with Session(engine) as db, db.begin():
        user = db.scalars(select(User)).one()
        if legacy:
            user.password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(CREDENTIALS["password"])
        original = user.password_hash
    response = client.post("/api/auth/login", json=CREDENTIALS)
    assert response.status_code == 200 and original not in response.text
    with Session(engine) as db:
        stored = db.scalar(select(User.password_hash))
    assert (stored != original) is legacy
    assert PasswordHasher().verify(stored, CREDENTIALS["password"])
    assert not PasswordHasher().check_needs_rehash(stored)


def test_rotation_expiry_and_disabled_account(identity_client):
    client, engine = identity_client
    client.post("/api/auth/register", json=CREDENTIALS)
    previous = client.post("/api/auth/login", json=CREDENTIALS).cookies[COOKIE]
    current = client.post("/api/auth/login", json=CREDENTIALS).cookies[COOKIE]
    assert current != previous
    with Session(engine) as db:
        assert db.scalars(select(UserSession)).one().token_hash == hashlib.sha256(current.encode()).hexdigest()
        db.execute(update(UserSession).values(expires_at=utc_now() - timedelta(seconds=1)))
        db.commit()
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 200
    with Session(engine) as db:
        db.execute(update(User).values(status="disabled"))
        db.commit()
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 401


def test_demo_authorization_uses_cookie_identity(demo_client):
    with demo_client(Settings(database_url="sqlite:///:memory:")) as owner:
        owner_id = owner.get("/api/auth/me").json()["id"]
        assert owner.get("/api/projects").status_code == 200
        assert owner.get("/api/projects/memora").json()["id"] == "memora"
        owner.cookies.clear()
        for endpoint in ("/api/projects", "/api/projects/memora/memories", "/api/geniffy/status"):
            assert owner.get(endpoint, headers={"X-User-Id": owner_id}).status_code == 401
        assert owner.post("/api/projects", json={"id": "foreign", "name": "Foreign", "space": "foreign"}).status_code == 401
        assert owner.post("/api/auth/register", json=CREDENTIALS).status_code == 202
        assert owner.post("/api/auth/login", json=CREDENTIALS).status_code == 200
        assert owner.get("/api/auth/me", headers={"X-User-Id": owner_id}).json()["id"] != owner_id
        assert owner.get("/api/projects/memora", headers={"X-User-Id": owner_id}).status_code == 403
        assert owner.delete("/api/projects/memora/memories/source1", headers={"X-User-Id": owner_id}).status_code == 403


def test_service_profile_never_uses_demo_owner_mapping(tmp_path, demo_client):
    url = f"sqlite:///{(tmp_path / 'service.db').as_posix()}"
    engine = create_database_engine(url)
    initialize_database(engine, demo_space="team_nova")
    engine.dispose()
    with demo_client(Settings(profile="service", database_url=url)) as client:
        assert client.get("/api/auth/me").json()["demo_access"] is False
        assert client.get("/api/projects").status_code == 403
        assert client.get("/api/geniffy/status").status_code == 403


def test_origin_required_and_validation_does_not_echo_password(identity_client):
    client, _ = identity_client
    assert client.post("/api/auth/register", json=CREDENTIALS, headers={"Origin": "https://other.example.com"}).status_code == 403
    del client.headers["Origin"]
    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 403
    client.headers["Origin"] = ORIGIN
    result = client.post("/api/auth/register", json={"email": "invalid", "password": "private"})
    assert result.status_code == 422 and "private" not in result.text


def test_login_is_rate_limited(identity_client):
    client, _ = identity_client
    for _ in range(12):
        assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 401
    limited = client.post("/api/auth/login", json=CREDENTIALS)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
