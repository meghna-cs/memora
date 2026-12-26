import hashlib
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.database import create_database_engine
from backend.app.main import create_app
from backend.app.models import Base, User, WorkspaceInvitation, WorkspaceMembership, utc_now
from backend.app.workspace_members import InvitationAccessLogFilter
from test_workspaces import ORIGIN, create_workspace, login


@pytest.fixture
def invitations_app(tmp_path):
    url = f"sqlite:///{(tmp_path / 'invitations.db').as_posix()}"
    engine = create_database_engine(url)
    Base.metadata.create_all(engine)
    app = create_app(Settings(database_url=url, dev_invitation_links=True))
    with TestClient(app, headers={"Origin": ORIGIN}, raise_server_exceptions=False) as client:
        yield client, engine
    engine.dispose()


def workspace(client):
    return f"/api/workspaces/{create_workspace(client, 'Collaboration')['id']}"


def invite(client, base, email, role="member"):
    return client.post(f"{base}/invitations", json={"email": email, "role": role})


def invite_token(response):
    assert response.status_code == 201, response.text
    link = urlsplit(response.json()["development_link"])
    assert link.path == "/invitations/accept" and not link.query
    assert link.fragment.startswith("token=")
    token = link.fragment.removeprefix("token=")
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    return token


def respond(client, token, action="accept"):
    return client.post(f"/api/invitations/{action}", json={"token": token})


def enroll(client, base, account, role="member"):
    token = invite_token(invite(client, base, f"{account}@example.com", role))
    user_id = login(client, account)
    assert respond(client, token).status_code == 200
    return user_id


def test_matching_account_can_join_once_and_access_granted_projects(invitations_app):
    client, engine = invitations_app
    owner = login(client, "owner")
    base = workspace(client)
    project = client.post(f"{base}/projects", json={"name": "Shared project"}).json()
    created = invite(client, base, "NEW@EXAMPLE.COM")
    token = invite_token(created)
    second = invite_token(invite(client, base, "second@example.com"))
    assert second != token
    with Session(engine) as db:
        stored = db.get(WorkspaceInvitation, created.json()["id"])
        assert stored.token_digest == hashlib.sha256(token.encode()).hexdigest()
        assert stored.invited_email == "new@example.com" and stored.invited_user_id is None
        assert stored.invited_by == owner and stored.expires_at - stored.created_at == timedelta(days=7)
        assert token not in str(vars(stored))
    listing = client.get(f"{base}/invitations")
    assert token not in listing.text and "token_digest" not in listing.text and "development_link" not in listing.text
    assert invite(client, base, "new@example.com").status_code == 409
    assert invite(client, base, "owner@example.com").status_code == 409

    login(client, "outsider")
    assert respond(client, token).status_code == 404
    assert respond(client, token, "decline").status_code == 404
    assert client.get(f"{base}/members").status_code == 404
    assert client.get(f"{base}/projects/{project['id']}").status_code == 404

    member = login(client, "new")
    assert respond(client, token).json() == {"workspace_id": base.rsplit("/", 1)[-1], "status": "accepted"}
    assert respond(client, token).status_code == 409
    assert respond(client, token, "decline").status_code == 409
    assert client.get(base).json()["role"] == "member"
    assert client.get(f"{base}/projects/{project['id']}").status_code == 404
    login(client, "owner", register=False)
    assert client.put(f"{base}/projects/{project['id']}/access/{member}").status_code == 204
    login(client, "new", register=False)
    assert client.get(f"{base}/projects/{project['id']}").json()["name"] == "Shared project"
    assert client.get("/api/projects/memora").status_code == 403
    assert client.post(f"{base}/projects", json={"name": "Unauthorized"}).status_code == 403
    with Session(engine) as db:
        stored = db.get(WorkspaceInvitation, created.json()["id"])
        assert stored.invited_user_id == member and stored.accepted_at is not None


def test_expired_declined_and_revoked_links(invitations_app):
    client, engine = invitations_app
    login(client, "owner")
    base = workspace(client)
    first = invite(client, base, "invitee@example.com")
    old_token = invite_token(first)
    with Session(engine) as db:
        db.get(WorkspaceInvitation, first.json()["id"]).expires_at = utc_now() - timedelta(seconds=1)
        db.commit()
    assert client.get(f"{base}/invitations").json()[0]["status"] == "expired"
    second = invite(client, base, "invitee@example.com")
    second_token = invite_token(second)
    third = invite(client, base, "revoked@example.com")
    revoked = invite_token(third)
    endpoint = f"{base}/invitations/{third.json()['id']}/revoke"
    assert client.post(endpoint).status_code == 204
    assert client.post(endpoint).status_code == 409
    login(client, "invitee")
    assert respond(client, old_token).status_code == 409
    assert client.post(f"/api/invitations/{second_token}/decline").json()["status"] == "declined"
    assert respond(client, second_token).status_code == 409
    assert client.get(base).status_code == 404
    login(client, "revoked")
    assert respond(client, revoked).status_code == 409
    with Session(engine) as db:
        assert db.get(WorkspaceInvitation, first.json()["id"]).status == "expired"
        assert db.get(WorkspaceInvitation, second.json()["id"]).declined_at is not None
        assert db.get(WorkspaceInvitation, third.json()["id"]).revoked_at is not None


def test_role_permissions_and_transfer(invitations_app):
    client, engine = invitations_app
    owner = login(client, "owner")
    base = workspace(client)
    admin = enroll(client, base, "admin", "admin")
    login(client, "owner", register=False)
    peer = enroll(client, base, "peer", "admin")
    login(client, "owner", register=False)
    member = enroll(client, base, "member")
    members = f"{base}/members"
    transfer = f"{base}/transfer-ownership"
    assert {row["role"] for row in client.get(members).json()} == {"owner", "admin", "member"}
    assert client.get(f"{base}/invitations").status_code == 403
    assert invite(client, base, "new@example.com").status_code == 403
    assert client.delete(f"{members}/{admin}").status_code == 403
    assert client.patch(f"{members}/{admin}", json={"role": "member"}).status_code == 403
    assert client.post(transfer, json={"user_id": member}).status_code == 403

    login(client, "admin", register=False)
    assert invite(client, base, "new@example.com", "admin").status_code == 403
    pending = invite(client, base, "new@example.com").json()
    assert all(item["invited_role"] == "member" for item in client.get(f"{base}/invitations").json())
    assert client.post(f"{base}/invitations/{pending['id']}/revoke").status_code == 403
    assert client.delete(f"{members}/{owner}").status_code == 403
    assert client.delete(f"{members}/{peer}").status_code == 403
    assert client.patch(f"{members}/{member}", json={"role": "admin"}).status_code == 403
    assert client.post(transfer, json={"user_id": admin}).status_code == 403
    assert client.delete(f"{members}/{member}").status_code == 204
    login(client, "member", register=False)
    assert client.get(f"{base}/projects").status_code == 404

    login(client, "owner", register=False)
    assert client.delete(f"{members}/{owner}").status_code == 409
    assert client.patch(f"{members}/{owner}", json={"role": "admin"}).status_code == 409
    assert client.patch(f"{members}/{peer}", json={"role": "owner"}).status_code == 422
    assert client.patch(f"{members}/{peer}", json={"role": "member"}).status_code == 204
    assert client.post(transfer, json={"user_id": owner}).status_code == 409
    assert client.post(transfer, json={"user_id": str(uuid4())}).status_code == 404
    assert client.post(transfer, json={"user_id": peer}).status_code == 204
    assert client.delete(f"{members}/{peer}").status_code == 403
    with Session(engine) as db:
        rows = db.scalars(select(WorkspaceMembership)).all()
        assert {row.user_id: row.role for row in rows} == {owner: "admin", admin: "admin", peer: "owner"}
        assert [row.user_id for row in rows if row.owner_workspace_id] == [peer]
    login(client, "peer", register=False)
    assert client.delete(f"{members}/{admin}").status_code == 204


def test_ownership_transfer_rolls_back_when_promotion_fails(invitations_app):
    client, engine = invitations_app
    owner = login(client, "owner")
    base = workspace(client)
    member = enroll(client, base, "member")
    login(client, "owner", register=False)
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TRIGGER fail_owner_promotion BEFORE UPDATE OF role ON workspace_membership
            WHEN NEW.role = 'owner' BEGIN SELECT RAISE(ABORT, 'simulated promotion failure'); END
        """))
    assert client.post(f"{base}/transfer-ownership", json={"user_id": member}).status_code == 500
    with Session(engine) as db:
        rows = db.scalars(select(WorkspaceMembership)).all()
        assert {row.user_id: row.role for row in rows} == {owner: "owner", member: "member"}
        assert [row.user_id for row in rows if row.owner_workspace_id] == [owner]


def test_invitation_constraints_and_concurrent_acceptance(invitations_app):
    client, engine = invitations_app
    login(client, "owner")
    base = workspace(client)
    invitation = invite(client, base, "member@example.com")
    token = invite_token(invitation)
    with Session(engine) as db:
        original = db.get(WorkspaceInvitation, invitation.json()["id"])
        db.add(WorkspaceInvitation(id=str(uuid4()), workspace_id=original.workspace_id, status="pending",
                                   invited_email=original.invited_email, invited_by=original.invited_by,
                                   token_digest="0" * 64, expires_at=original.expires_at, invited_role="member"))
        with pytest.raises(IntegrityError):
            db.commit()
    member = login(client, "member")
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(respond, client, token) for _ in range(2)]
        assert sorted(result.result().status_code for result in requests) == [200, 409]
    with Session(engine) as db:
        rows = db.scalars(select(WorkspaceMembership).where(WorkspaceMembership.user_id == member)).all()
        assert len(rows) == 1


def test_cross_workspace_and_forged_identity(invitations_app):
    client, _ = invitations_app
    owner = login(client, "owner")
    base = workspace(client)
    invitation = invite(client, base, "other@example.com")
    token = invite_token(invitation)
    other = login(client, "other")
    other_base = workspace(client)
    assert client.post(f"{other_base}/invitations/{invitation.json()['id']}/revoke").status_code == 404
    assert client.post(f"{base}/invitations/{invitation.json()['id']}/revoke").status_code == 404
    assert client.delete(f"{other_base}/members/{owner}").status_code == 404
    assert client.post(f"{other_base}/invitations", json={"email": "a@example.com", "role": "member",
                                                       "invited_by": owner}).status_code == 422
    assert client.post("/api/invitations/accept", json={"token": token, "user_id": other}).status_code == 422
    assert client.post(f"{other_base}/transfer-ownership", json={"user_id": owner,
                                                               "owner_id": owner}).status_code == 422
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get(f"{base}/members").status_code == 401
    assert client.get(f"{base}/invitations").status_code == 401
    assert respond(client, token).status_code == 401
    assert respond(client, token, "decline").status_code == 401


def test_existing_identity_is_pinned_and_production_never_returns_link(invitations_app, tmp_path):
    client, engine = invitations_app
    known = login(client, "known")
    login(client, "owner")
    base = workspace(client)
    existing = invite(client, base, "KNOWN@example.com")
    token = invite_token(existing)
    with Session(engine) as db:
        assert db.get(WorkspaceInvitation, existing.json()["id"]).invited_user_id == known
        db.get(User, known).email = "renamed@example.com"
        db.commit()
    login(client, "known")
    assert respond(client, token).status_code == 404

    url = f"sqlite:///{(tmp_path / 'service.db').as_posix()}"
    service_engine = create_database_engine(url)
    Base.metadata.create_all(service_engine)
    service_engine.dispose()
    with TestClient(create_app(Settings(profile="service", database_url=url)), headers={"Origin": ORIGIN}) as service:
        login(service, "service-owner")
        response = invite(service, workspace(service), "recipient@example.com")
        assert response.status_code == 201
        assert "development_link" not in response.json() and "token_digest" not in response.json()
        assert service.post(f"/api/invitations/{token}/accept").status_code == 404
    for options in [{"profile": "service"}, {"frontend_origin": "https://memora.example.com"}]:
        with pytest.raises(ValidationError, match="HTTP loopback"):
            Settings(dev_invitation_links=True, **options)


def test_access_log_redacts_development_token():
    secret_path = "/api/invitations/" + "x" * 43 + "/accept"
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s",
                               ("localhost", "POST", secret_path, "1.1", 200), None)
    assert InvitationAccessLogFilter().filter(record)
    assert secret_path not in record.getMessage() and "[redacted]" in record.getMessage()
