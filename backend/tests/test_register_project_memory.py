from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest

from backend import register_project_memory as cli


HOST = "test.example.invalid"
DATABASE = "expected-db"
URL = f"postgresql://offline-user:offline-password@{HOST}/{DATABASE}?sslmode=verify-full"
ARGS = [
    "--activate", "--database-host", HOST, "--database-name", DATABASE,
    "--workspace", "00000000-0000-4000-8000-000000000001",
    "--project", "00000000-0000-4000-8000-000000000002",
    "--credential-id", "00000000-0000-4000-8000-000000000003",
    "--key-id", "123", "--expires-at", "2027-01-01T00:00:00Z",
]


@pytest.mark.parametrize(("client_tls", "actual_database", "expected_exit"), [
    (True, DATABASE, 0),
    (False, DATABASE, 1),
    (True, "other-db", 1),
])
def test_registration_checks_client_tls_and_database(monkeypatch, capsys, client_tls, actual_database, expected_exit):
    connection = Mock()
    connection.connection.driver_connection.pgconn.ssl_in_use = client_tls
    connection.execute.return_value.scalar_one.return_value = actual_database
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    initializer = Mock()
    registration = Mock(return_value="MEMORA_PROJECT_KEY_TEST")
    prompt = Mock(side_effect=[URL, "gnf_live_offline_fixture"])
    monkeypatch.setattr(cli, "create_database_engine", Mock(return_value=engine))
    monkeypatch.setattr(cli, "initialize_database", initializer)
    monkeypatch.setattr(cli, "register", registration)
    monkeypatch.setattr(cli, "private_prompt", prompt)

    assert cli.main(ARGS) == expected_exit

    assert [str(call.args[0]) for call in connection.execute.call_args_list] == ["SELECT current_database()"]
    engine.dispose.assert_called_once_with()
    output = capsys.readouterr()
    for secret in (URL, "offline-user", "offline-password", "gnf_live_offline_fixture"):
        assert secret not in output.out and secret not in output.err
    if expected_exit == 0:
        initializer.assert_called_once_with(engine, require_revision=True)
        registration.assert_called_once()
        assert prompt.call_count == 2
    else:
        initializer.assert_not_called()
        registration.assert_not_called()
        assert prompt.call_count == 1
        assert f"Expected database={DATABASE!r}; current_database()={actual_database!r}; " in output.err
        assert f"libpq_client_tls={client_tls}." in output.err


@pytest.mark.parametrize(("old", "new"), [
    (HOST, "other.example.invalid"),
    (DATABASE, "other-db"),
    ("sslmode=verify-full", "sslmode=require"),
])
def test_registration_rejects_invalid_url_before_engine_creation(monkeypatch, capsys, old, new):
    engine_factory = Mock()
    monkeypatch.setattr(cli, "create_database_engine", engine_factory)
    monkeypatch.setattr(cli, "private_prompt", Mock(return_value=URL.replace(old, new)))

    assert cli.main(ARGS) == 1

    engine_factory.assert_not_called()
    assert capsys.readouterr().err.strip() == "Use the approved PostgreSQL host and database with sslmode=verify-full."


@pytest.mark.parametrize(("endpoint", "status", "payload", "header_id", "diagnostic"), [
    ("/v1/me", 403, {"error": {"code": "out_of_scope", "message": URL}}, "5f0c2a91d3e4",
     "/v1/me: provider HTTP rejection (403), code=out_of_scope, request_id=5f0c2a91d3e4."),
    ("/v1/sources", 401, {"error": {"code": "bad_key", "request_id": "0123456789ab"}}, "gnf_live_offline_fixture",
     "/v1/sources: provider HTTP rejection (401), code=bad_key, request_id=0123456789ab."),
    ("/v1/sources", 403, {"error": {"code": "offline-password", "request_id": URL}}, "offline-user",
     "/v1/sources: provider HTTP rejection (403)."),
    ("/v1/me", 200, {}, None, "/v1/me: local scope rejection (limited missing)."),
    ("/v1/me", 200, {"limited": False}, None, "/v1/me: local scope rejection (limited is not true)."),
    ("/v1/me", 200, {"limited": True, "space": URL}, None,
     "/v1/me: local scope rejection (returned space mismatched)."),
    ("/v1/sources", 200, {}, None, "/v1/sources: provider response did not contain a sources list."),
])
def test_registration_reports_verification_failure_without_writes(monkeypatch, capsys, endpoint, status,
                                                                 payload, header_id, diagnostic):
    key = "gnf_live_offline_fixture"
    project_id = UUID(ARGS[ARGS.index("--project") + 1])
    space = f"memora-wp-{project_id.hex}"
    project = SimpleNamespace(id=str(project_id), provider_space=space, provider_account_binding=None)
    job = SimpleNamespace(target_space=space, status="queued", phase="materialize", attempt_number=0,
                          attempt_id=None, lease_token=None, started_at=None, completed_at=None)
    connection = Mock()
    connection.connection.driver_connection.pgconn.ssl_in_use = True
    connection.execute.return_value.scalar_one.return_value = DATABASE
    engine = Mock()
    engine.connect.return_value = nullcontext(connection)
    session = Mock()
    session.begin.return_value = nullcontext()
    session.scalar.side_effect = [project, None, None, job]
    session.get.return_value = None
    calls = []

    def provider(request):
        path = request.url.path
        calls.append(path)
        assert request.method == "GET" and request.headers["X-Geniffy-Space"] == space
        assert request.headers["Authorization"] == f"Bearer {key}"
        assert dict(request.url.params) == ({} if path == "/v1/me" else {"limit": "1"})
        if path == endpoint:
            return httpx.Response(status, json=payload, headers={"X-Request-ID": header_id} if header_id else {})
        return httpx.Response(200, json={"limited": True})

    geniffy = cli.Geniffy
    monkeypatch.setattr(cli, "Geniffy", lambda *args, **kwargs: geniffy(
        args[0], args[1], httpx.MockTransport(provider), **kwargs))
    monkeypatch.setattr(cli, "Session", Mock(return_value=nullcontext(session)))
    monkeypatch.setattr(cli, "create_database_engine", Mock(return_value=engine))
    monkeypatch.setattr(cli, "initialize_database", Mock())
    monkeypatch.setattr(cli, "private_prompt", Mock(side_effect=[URL, key]))

    assert cli.main(ARGS) == 1

    assert calls == (["/v1/me"] if endpoint == "/v1/me" else ["/v1/me", "/v1/sources"])
    session.add.assert_not_called()
    session.flush.assert_not_called()
    session.execute.assert_not_called()
    assert (job.status, job.phase, job.completed_at) == ("queued", "materialize", None)
    engine.dispose.assert_called_once_with()
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.strip() == f"Geniffy verification {diagnostic}"
    for secret in (URL, key, "offline-user", "offline-password"):
        assert secret not in output.err
