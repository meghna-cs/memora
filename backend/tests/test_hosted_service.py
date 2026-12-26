from urllib.parse import urlsplit
from threading import Event
from time import monotonic, time
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app import main
from backend.app import config as app_config
from backend.app.auth import issue_signup_code, signup_signature
from backend.app.config import Settings
from backend.app.database import create_database_engine, initialize_database
from backend.app.invitation_delivery import InvitationDelivery
from backend.app.models import Project
from test_migrations import upgrade

ORIGIN = "https://memora.example.com"
TEST_SIGNUP_KEY = "s" * 43
HOSTED_DB = "postgresql://database.example.com/memora?sslmode=verify-full"


def test_hosted_settings_refuse_unsafe_database_and_demo_config(tmp_path):
    config = {"profile": "service", "frontend_origin": ORIGIN, "database_url": HOSTED_DB, "web_dist": tmp_path}
    assert Settings(**config).web_dist == tmp_path
    for override in ({"database_url": "sqlite:///:memory:"}, {"database_url": HOSTED_DB.split("?")[0]},
                     {"frontend_origin": "http://localhost:5173"}, {"profile": "demo"}, {"key": "fixture"}):
        with pytest.raises(ValidationError):
            Settings(**{**config, **override})


@pytest.mark.parametrize("override", [
    {"frontend_origin": "http://127.0.0.1:8443"},
    {"database_url": "postgresql://memora-smoke-pg/memora_smoke?sslmode=disable"},
    {"database_url": "postgresql://memora-smoke-pg/memora_smoke?sslmode=require"},
])
def test_hosted_validation_has_no_loopback_or_docker_tls_exception(tmp_path, override):
    settings = {"profile": "service", "frontend_origin": "https://127.0.0.1:8443",
                "database_url": HOSTED_DB, "web_dist": tmp_path}
    with pytest.raises(ValidationError, match="HTTPS origin, and PostgreSQL with sslmode=verify-full"):
        Settings(**{**settings, **override})


def test_hosted_environment_without_database_fails_without_reading_dotenv(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORA_LOAD_DOTENV", "0")
    monkeypatch.setenv("MEMORA_WEB_DIST", str(tmp_path))
    monkeypatch.setenv("MEMORA_PROFILE", "service")
    monkeypatch.setenv("FRONTEND_ORIGIN", ORIGIN)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def unexpected(_path):
        pytest.fail("Hosted startup must not read .env.")

    monkeypatch.setattr(app_config, "dotenv_values", unexpected)
    with pytest.raises(ValidationError, match="PostgreSQL with sslmode=verify-full"):
        Settings.load()


def test_hosted_startup_requires_current_revision(tmp_path, caplog):
    engine = create_database_engine(f"sqlite:///{(tmp_path / 'hosted-revision.db').as_posix()}")
    upgrade(engine, "0006_provider_provisioning")
    with pytest.raises(RuntimeError, match="current MEMORA Alembic revision"):
        initialize_database(engine, require_revision=True)
    assert "phase=startup stage=revision_check category=revision_mismatch" in caplog.text
    upgrade(engine)
    initialize_database(engine, require_revision=True)
    engine.dispose()


@pytest.fixture
def hosted_api(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    (root / "index.html").write_text('<html><div id="root">shell</div></html>', encoding="utf-8")
    (root / "assets").mkdir()
    (root / "assets" / "index.js").write_text('console.log("fixture")', encoding="utf-8")
    engine = create_database_engine(f"sqlite:///{(tmp_path / 'hosted.db').as_posix()}")
    upgrade(engine)
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    config = Settings(profile="service", frontend_origin=ORIGIN, database_url=HOSTED_DB, web_dist=root,
                      signup_key=TEST_SIGNUP_KEY)
    return config, engine


@pytest.fixture
def hosted_client(hosted_api):
    config, engine = hosted_api
    with TestClient(main.create_app(config), base_url=ORIGIN) as client:
        yield client, engine


def signup(client, email):
    credentials = {"email": email, "password": "hosted-test-password"}
    code = issue_signup_code(TEST_SIGNUP_KEY, email)
    assert client.post("/api/auth/register", json={**credentials, "signup_code": code}).status_code == 202
    response = client.post("/api/auth/login", json=credentials)
    assert response.status_code == 200
    return response


def test_hosted_signup_closed_without_key(hosted_api):
    config, _ = hosted_api
    with TestClient(main.create_app(config.model_copy(update={"signup_key": SecretStr("")})),
                    base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        response = client.post("/api/auth/register", json={"email": "closed@example.com", "password": "hosted-test-password"})
    assert response.status_code == 403
    assert "Registration is closed" in response.json()["detail"]


def test_hosted_public_signup_keeps_login_and_project_pause(hosted_api, monkeypatch):
    config, engine = hosted_api
    existing_email = "existing@example.com"
    with TestClient(main.create_app(config), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        signup(client, existing_email)

    monkeypatch.setenv("MEMORA_PROFILE", "service")
    monkeypatch.setenv("MEMORA_WEB_DIST", str(config.web_dist))
    monkeypatch.setenv("FRONTEND_ORIGIN", ORIGIN)
    monkeypatch.setenv("DATABASE_URL", HOSTED_DB)
    monkeypatch.setenv("MEMORA_PUBLIC_SIGNUP_ENABLED", "true")
    monkeypatch.delenv("MEMORA_SIGNUP_KEY", raising=False)
    monkeypatch.setenv("MEMORA_PROJECT_CREATION_ENABLED", "false")
    credentials = {"email": "public@example.com", "password": "hosted-test-password"}
    with TestClient(main.create_app(), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        assert client.post("/api/auth/register", json={**credentials, "password": "short"}).status_code == 422
        denied = client.post("/api/auth/register", json=credentials, headers={"Origin": "https://foreign.example.com"})
        assert denied.status_code == 403
        assert client.post("/api/auth/register", json=credentials).status_code == 202
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        workspace = client.post("/api/workspaces", json={"name": "Public signup workspace"})
        assert workspace.status_code == 201
        blocked = client.post(f"/api/workspaces/{workspace.json()['id']}/projects", json={"name": "Paused project"})
        assert blocked.status_code == 503 and "temporarily paused" in blocked.json()["detail"]
        existing = client.post("/api/auth/login", json={**credentials, "email": existing_email})
        assert existing.status_code == 200
        assert client.get("/api/workspaces").json() == []
    with engine.connect() as db:
        assert db.exec_driver_sql("SELECT count(*) FROM provisioning_job").scalar_one() == 0


@pytest.mark.parametrize("public_signup_enabled", [False, True])
def test_hosted_signup_requires_valid_email_bound_code(hosted_api, public_signup_enabled):
    config, _ = hosted_api
    with TestClient(main.create_app(config.model_copy(update={"public_signup_enabled": public_signup_enabled})),
                    base_url=ORIGIN) as client:
        assert_email_bound_signup_code(client)


def assert_email_bound_signup_code(client):
    email = "approved@example.com"
    code = issue_signup_code(TEST_SIGNUP_KEY, email)
    credentials = {"email": email, "password": "hosted-test-password"}
    headers = {"Origin": ORIGIN}
    expired = int(time()) - 1
    for data in (credentials, {**credentials, "email": "other@example.com", "signup_code": code},
                 {**credentials, "signup_code": f"v1.{expired}.{signup_signature(TEST_SIGNUP_KEY, email, expired)}"}):
        denied = client.post("/api/auth/register", json=data, headers=headers)
        assert denied.status_code == 403 and code not in denied.text
    valid = client.post("/api/auth/register", json={**credentials, "email": email.upper(), "signup_code": code}, headers=headers)
    assert valid.status_code == 202 and code not in valid.text


def test_hosted_spa_and_https_session_share_origin(hosted_client):
    client, engine = hosted_client
    with Session(engine) as db:
        assert db.get(Project, "memora") is None
    assert client.get("/").status_code == 200
    navigation = {"Accept": "text/html"}
    for path in ("/signup", "/login", "/app/workspaces/one/projects/two", "/invitations/accept"):
        page = client.get(path, headers=navigation)
        assert page.status_code == 200 and "shell" in page.text, path
        assert page.headers["Referrer-Policy"] == "no-referrer"
    assert client.get("/assets/index.js").status_code == 200
    for path in ("/api/missing", "/api", "/assets/missing.js", "/openapi.json"):
        assert client.get(path, headers=navigation).status_code == 404
    assert client.get("/api/workspaces").status_code == 401
    credentials = {"email": "hosted@example.com", "password": "hosted-test-password"}
    registration = {**credentials, "signup_code": issue_signup_code(TEST_SIGNUP_KEY, credentials["email"])}
    assert client.post("/api/auth/register", json=registration).status_code == 403
    assert client.post("/api/auth/register", json=registration, headers={"Origin": ORIGIN}).status_code == 202
    login = client.post("/api/auth/login", json=credentials, headers={"Origin": ORIGIN})
    cookie = login.headers["Set-Cookie"].lower()
    assert cookie.startswith("__host-memora_session=")
    assert all(flag in cookie for flag in ["secure", "httponly", "samesite=lax", "path=/"])
    assert "domain=" not in cookie
    assert login.headers["Cache-Control"] == "no-store"
    assert client.post("/api/workspaces", json={"name": "Hosted workspace"}, headers={"Origin": ORIGIN}).status_code == 201
    assert client.get("/api/projects/memora").status_code == 403
    assert client.get("/api/geniffy/status").status_code == 403
    workspace = client.get("/api/workspaces").json()[0]["id"]
    assert client.post(f"/api/workspaces/{workspace}/invitations", headers={"Origin": ORIGIN},
                       json={"email": "recipient@example.com", "role": "member"}).status_code == 503


def test_hosted_origin_and_cookie_preflight(hosted_client):
    client, _ = hosted_client
    headers = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Content-Type"}
    allowed = client.options("/api/auth/login", headers={**headers, "Origin": ORIGIN})
    assert allowed.status_code == 200
    assert allowed.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert allowed.headers["Access-Control-Allow-Credentials"] == "true"
    foreign = "https://untrusted.example.com"
    rejected = client.options("/api/auth/login", headers={**headers, "Origin": foreign})
    assert rejected.status_code == 400 and "Access-Control-Allow-Origin" not in rejected.headers
    rejected = client.post("/api/auth/login", headers={"Origin": foreign}, json={})
    assert rejected.status_code == 403 and "Access-Control-Allow-Origin" not in rejected.headers
    assert client.get("/api/health", headers={"Host": "untrusted.example.com"}).status_code == 400


def test_health_checks_database_without_exposing_failure(hosted_client, monkeypatch, caplog):
    client, engine = hosted_client
    assert client.get("/api/ready").json() == {"status": "ready"}

    def unavailable():
        raise OperationalError("SELECT 1", {}, RuntimeError("fixture-private-message"))

    monkeypatch.setattr(engine, "connect", unavailable)
    assert client.get("/api/health").status_code == 200
    readiness = client.get("/api/ready")
    assert readiness.status_code == 503
    assert readiness.json() == {"status": "unavailable"}
    assert readiness.headers["Cache-Control"] == "no-store"
    assert "event=database_failure phase=readiness stage=connect" in caplog.text
    assert "fixture-private-message" not in caplog.text


def test_ready_logs_host_rejection_without_logging_host(hosted_client, monkeypatch, caplog):
    client, engine = hosted_client

    def unexpected():
        pytest.fail("A rejected probe must not reach the database.")

    monkeypatch.setattr(engine, "connect", unexpected)
    response = client.get("/api/ready", headers={"Host": "private-untrusted-name.example.com"})
    assert response.status_code == 400
    assert "category=host_rejected status=400" in caplog.text
    assert "private-untrusted-name" not in caplog.text


@pytest.mark.parametrize("blocked_stage", ["connect", "probe"])
def test_readiness_deadline_preserves_liveness_and_limits_inflight_checks(
    hosted_client, monkeypatch, caplog, blocked_stage,
):
    client, engine = hosted_client
    original_connect = engine.connect
    release = Event()
    calls = []
    monkeypatch.setattr(main, "READINESS_TIMEOUT_SECONDS", 0.1)

    class BlockedQuery:
        def execute(self, _statement):
            assert release.wait(5)

    @contextmanager
    def connect():
        calls.append("connect")
        if blocked_stage == "connect":
            assert release.wait(5)
            with original_connect() as connection:
                yield connection
        else:
            yield BlockedQuery()

    monkeypatch.setattr(engine, "connect", connect)
    try:
        started = monotonic()
        first = client.get("/api/ready")
        second = client.get("/api/ready")
        assert monotonic() - started < 1.5
        assert first.status_code == second.status_code == 503
        assert first.json() == {"status": "unavailable"}
        assert calls == ["connect"]
        assert client.get("/api/health").json() == {"status": "ok"}
        assert f"stage={blocked_stage} category=deadline_exceeded status=503 timeout_ms=100" in caplog.text
    finally:
        release.set()
    assert client.get("/api/ready").json() == {"status": "ready"}


def test_hosted_startup_logs_tls_category_and_suppresses_sensitive_cause(hosted_api, monkeypatch, caplog):
    config, engine = hosted_api
    private_values = ("postgresql://user:private-db-password@private-db.test/db", "gnf_live_private_key",
                      "Bearer private-access-token", "private-root-file")

    def unavailable():
        raise OperationalError("private query text", {"secret": "private-bound-value"}, RuntimeError(
            f'root certificate file "{private_values[3]}" does not exist: {" ".join(private_values)}'
        ))

    monkeypatch.setattr(engine, "connect", unavailable)
    with pytest.raises(RuntimeError, match=r"^The hosted MEMORA database is unavailable during startup\.$") as error:
        with TestClient(main.create_app(config), base_url=ORIGIN):
            pass
    assert error.value.__cause__ is None and error.value.__suppress_context__
    assert "phase=startup stage=connect category=tls_ca_unavailable exception_type=OperationalError" in caplog.text
    assert all(value not in caplog.text for value in (*private_values, "private query text", "private-bound-value"))
    assert all(record.exc_info is None for record in caplog.records)


def test_hosted_startup_distinguishes_revision_permission_from_missing_revision(hosted_api, caplog):
    config, engine = hosted_api

    class InsufficientPrivilege(Exception):
        sqlstate = "42501"

    def deny_revision(_conn, _cursor, statement, _params, _context, _many):
        if "SELECT version_num" in statement:
            raise OperationalError(statement, {}, InsufficientPrivilege("permission denied: private-role-name"))

    event.listen(engine, "before_cursor_execute", deny_revision)
    with pytest.raises(RuntimeError, match="unavailable during startup"):
        with TestClient(main.create_app(config), base_url=ORIGIN):
            pass
    assert "phase=startup stage=revision_check category=insufficient_privilege" in caplog.text
    assert "driver_exception_type=InsufficientPrivilege sqlstate=42501" in caplog.text
    assert "private-role-name" not in caplog.text


def test_hosted_invitation_email_keeps_link_out_of_api_and_joins_real_workspace(hosted_api):
    config, _ = hosted_api
    config = Settings(**config.model_dump(exclude={"invitation_from", "resend_api_key"}),
                      invitation_from="invitations@example.com", resend_api_key="re_sending_fixture")
    messages = []

    def submit(request):
        import json

        assert str(request.url) == "https://api.resend.com/emails"
        assert request.headers["Authorization"] == "Bearer re_sending_fixture"
        assert request.headers["Idempotency-Key"].startswith("memora-invite-")
        messages.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "email-fixture"})

    transport = httpx.MockTransport(submit)
    with TestClient(main.create_app(config, invitation_transport=transport), base_url=ORIGIN,
                    headers={"Origin": ORIGIN}) as client:
        signup(client, "owner@example.com")
        workspace = client.post("/api/workspaces", json={"name": "Hosted"}).json()["id"]
        endpoint = f"/api/workspaces/{workspace}/invitations"
        created = client.post(endpoint, json={"email": "collaborator@example.com", "role": "member"})
        assert created.status_code == 201 and created.json()["delivery_status"] == "submitted"
        assert messages[0]["to"] == ["collaborator@example.com"]
        link = next(line for line in messages[0]["text"].splitlines() if line.startswith("https://"))
        assert urlsplit(link).path == "/invitations/accept" and not urlsplit(link).query
        token = urlsplit(link).fragment.removeprefix("token=")
        assert token and token not in created.text and token not in client.get(endpoint).text
        assert "development_link" not in created.json()
        client.post("/api/auth/logout")
        signup(client, "collaborator@example.com")
        assert client.post("/api/invitations/accept", json={"token": token}).status_code == 200
        assert client.get(f"/api/workspaces/{workspace}").json()["role"] == "member"


def test_delivery_failure_does_not_log_sensitive_provider_body(caplog):
    def submit(_request):
        return httpx.Response(503, text="fixture-secret-from-provider-body")

    sender = InvitationDelivery("invitations@example.com", SecretStr("re_sending_fixture"),
                                transport=httpx.MockTransport(submit))
    try:
        assert sender.send("one", "recipient@example.com", f"{ORIGIN}/invitations/accept#token=fixture-token") == "unconfirmed"
    finally:
        sender.close()
    assert "could not be confirmed" in caplog.text
    assert "fixture-secret-from-provider-body" not in caplog.text and "fixture-token" not in caplog.text
