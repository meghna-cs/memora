from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.database import create_database_engine
from backend.app.main import create_app
from backend.app.models import Base, ProvisioningJob, Workspace, WorkspaceMembership, WorkspaceProject

ORIGIN = "http://localhost:5173"
PASSWORD = "workspace-test-password"
BASE = "/api/workspaces"


@pytest.fixture
def workspace_api(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'workspace-api.db').as_posix()}"
    engine = create_database_engine(database_url)
    Base.metadata.create_all(engine)
    try:
        app = create_app(Settings(profile="service", database_url=database_url))
        with TestClient(app, headers={"Origin": ORIGIN}, raise_server_exceptions=False) as client:
            yield client, engine
    finally:
        engine.dispose()


def login(client, account, *, register=True):
    credentials = {"email": f"{account}@example.com", "password": PASSWORD}
    if register:
        assert client.post("/api/auth/register", json=credentials).status_code == 202
    response = client.post("/api/auth/login", json=credentials)
    assert response.status_code == 200
    return response.json()["id"]


def create_workspace(client, name):
    response = client.post(BASE, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def test_project_limit_counts_pending_failed_and_archived_projects(workspace_api):
    client, engine = workspace_api
    login(client, "limited-owner")
    first = create_workspace(client, "First workspace")["id"]
    second = create_workspace(client, "Second workspace")["id"]
    ids = []
    for index, workspace in enumerate((first, first, second)):
        response = client.post(f"{BASE}/{workspace}/projects", json={"name": f"Project {index}"})
        assert response.status_code == 201
        ids.append(response.json()["id"])
    assert client.post(f"{BASE}/{first}/projects/{ids[0]}/archive").status_code == 200
    with Session(engine) as db, db.begin():
        failed = db.scalar(select(ProvisioningJob).where(ProvisioningJob.project_id == ids[1]))
        failed.status = "permanently_failed"
    denied = client.post(f"{BASE}/{second}/projects", json={"name": "Additional project"})
    assert denied.status_code == 409 and "Archived and failed" in denied.json()["detail"]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(WorkspaceProject)) == 3
        assert db.scalar(select(func.count()).select_from(ProvisioningJob)) == 3
    assert client.post(f"{BASE}/{first}/projects/{ids[0]}/restore").status_code == 200


def test_creates_workspace_with_owner_and_collision_safe_slug(workspace_api):
    client, engine = workspace_api
    user_id = login(client, "creator")
    first = create_workspace(client, "  Persistence Team  ")
    second = create_workspace(client, first["name"])
    assert first["name"] == "Persistence Team"
    assert UUID(first["id"]).version == UUID(second["id"]).version == 4
    assert first["slug"] != second["slug"]
    assert first["role"] == second["role"] == "owner"
    assert {workspace["id"] for workspace in client.get(BASE).json()} == {first["id"], second["id"]}
    with Session(engine) as db:
        workspace = db.get(Workspace, first["id"])
        assert workspace.created_by == user_id
        owner = db.scalars(select(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace.id)).one()
        assert owner.user_id == user_id and owner.role == "owner" and owner.owner_workspace_id == workspace.id
        assert owner.joined_at and owner.created_at


def test_membership_isolates_listing_details_and_rename(workspace_api):
    client, engine = workspace_api
    login(client, "owner")
    first = create_workspace(client, "Shared team")
    second = create_workspace(client, "Other shared team")
    private = create_workspace(client, "Private team")
    member_id = login(client, "member")
    admin_id = login(client, "admin")
    with Session(engine) as db:
        for workspace, user, role in ((first, member_id, "member"), (second, member_id, "member"),
                                      (first, admin_id, "admin")):
            db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace["id"], user_id=user, role=role))
        db.commit()

    path = f"{BASE}/{first['id']}"
    assert client.get(path).json()["role"] == "admin"
    renamed = client.patch(path, json={"name": "Renamed by admin"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Renamed by admin"
    assert renamed.json()["slug"] == first["slug"]
    assert {workspace["id"] for workspace in client.get(BASE).json()} == {first["id"]}
    assert client.get(f"{BASE}/{private['id']}").status_code == 404
    assert client.patch(f"{BASE}/{private['id']}", json={"name": "Forbidden"}).status_code == 404

    login(client, "member", register=False)
    assert {workspace["id"] for workspace in client.get(BASE).json()} == {first["id"], second["id"]}
    assert client.get(path).json()["role"] == "member"
    assert client.patch(path, json={"name": "Forbidden"}).status_code == 403
    assert client.get(path).json()["name"] == "Renamed by admin"
    assert client.get(f"{BASE}/{private['id']}").json() == client.get(f"{BASE}/{uuid4()}").json()

    login(client, "owner", register=False)
    renamed = client.patch(path, json={"name": "Renamed by owner"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Renamed by owner"


def test_rejects_anonymous_requests_and_forged_identity(workspace_api):
    client, _ = workspace_api
    missing = f"{BASE}/{uuid4()}"
    assert client.get(BASE).status_code == 401
    assert client.post(BASE, json={"name": "Unauthenticated"}).status_code == 401
    assert client.get(missing).status_code == 401
    assert client.patch(missing, json={"name": "Unauthenticated"}).status_code == 401
    rightful_user = login(client, "rightful-user")
    workspace = create_workspace(client, "Private team")
    login(client, "outsider")
    assert client.post(BASE, json={"name": "Forged", "created_by": rightful_user}).status_code == 422
    assert client.post(BASE, json={"name": "Forged", "user_id": rightful_user, "role": "owner"}).status_code == 422
    assert client.get(f"{BASE}/{workspace['id']}", headers={"X-User-ID": rightful_user}).status_code == 404
    assert client.patch(f"{BASE}/{workspace['id']}", json={"name": "Forged", "user_id": rightful_user}).status_code == 422
    assert client.patch(f"{BASE}/{workspace['id']}", json={"name": "Forged"},
                        headers={"X-User-ID": rightful_user}).status_code == 404
    assert client.get(BASE).json() == []


def test_database_requires_one_owner_and_unique_memberships(workspace_api):
    client, engine = workspace_api
    owner_id = login(client, "owner")
    workspace_id = create_workspace(client, "Owner checks")["id"]
    member_id = login(client, "member")
    newcomer_id = login(client, "newcomer")
    with Session(engine) as db:
        db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace_id, user_id=member_id, role="member"))
        db.commit()

    bad_roles = [
        (member_id, "member", None),                # Duplicate membership.
        (owner_id, "member", None),                 # A second membership for the owner.
        (newcomer_id, "owner", workspace_id),         # A second owner for this workspace.
        (newcomer_id, "unexpected", None),            # An invalid role.
        (newcomer_id, "owner", None),                 # Owner marker is required.
    ]
    with Session(engine) as db:
        owner = db.scalars(select(WorkspaceMembership).where(WorkspaceMembership.owner_workspace_id == workspace_id)).one()
        db.delete(owner)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        member = db.scalars(select(WorkspaceMembership).where(WorkspaceMembership.user_id == member_id)).one()
        for user_id, role, owner_workspace_id in bad_roles:
            db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=workspace_id, user_id=user_id, role=role,
                                       owner_workspace_id=owner_workspace_id))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        assert db.get(WorkspaceMembership, member.id).role == "member"
        db.add(Workspace(id=str(uuid4()), name="Ownerless", slug="ownerless", created_by=owner_id))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert db.scalar(select(func.count()).select_from(Workspace)) == 1


def test_creation_rolls_back_when_owner_membership_fails(workspace_api):
    client, engine = workspace_api
    login(client, "owner")
    with engine.begin() as connection:
        connection.execute(text("CREATE TRIGGER fail_membership BEFORE INSERT ON workspace_membership "
                                "BEGIN SELECT RAISE(ABORT, 'fixture membership failure'); END"))
    assert client.post(BASE, json={"name": "Must roll back"}).status_code == 500
    assert client.get(BASE).json() == []
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Workspace)) == 0
        assert db.scalar(select(func.count()).select_from(WorkspaceMembership)) == 0


def test_workspace_owner_cannot_access_legacy_demo(demo_client):
    with demo_client(Settings(database_url="sqlite:///:memory:")) as client:
        assert client.get("/api/projects").status_code == 200
        login(client, "regular-user")
        assert create_workspace(client, "Independent workspace")["role"] == "owner"
        assert client.get("/api/projects/memora").status_code == 403
        assert client.get("/api/geniffy/status").status_code == 403


def create_project(client, path, name, repository_url=None):
    response = client.post(path, json={"name": name, "repository_url": repository_url})
    assert response.status_code == 201, response.text
    return response.json()


def test_project_lifecycle_keeps_identity_and_reserved_spaces(workspace_api):
    client, engine = workspace_api
    owner = login(client, "project-owner")
    workspace = create_workspace(client, "Engineering")
    base = f"{BASE}/{workspace['id']}/projects"
    first = create_project(client, base, "Runtime", "https://example.com/team/runtime")
    second = create_project(client, base, "Runtime")
    assert UUID(first["id"]).version == UUID(second["id"]).version == 4
    assert first["id"] != second["id"] and first["slug"] != second["slug"]
    assert first["workspace_id"] == workspace["id"]
    assert second["repository_url"] is None
    assert first["provider_status"] == second["provider_status"] == "pending_provisioning"
    assert "provider_space" not in first
    assert {row["id"] for row in client.get(base).json()} == {first["id"], second["id"]}
    with Session(engine) as db:
        stored = db.get(WorkspaceProject, first["id"])
        reservation = stored.provider_space
        assert stored.created_by == owner
        assert reservation == f"memora-wp-{UUID(first['id']).hex}"
        assert reservation != db.get(WorkspaceProject, second["id"]).provider_space

    path = f"{base}/{first['id']}"
    assert client.get(path).json() == first
    renamed = client.patch(path, json={"name": " Updated runtime "}).json()
    assert renamed["name"] == "Updated runtime" and renamed["id"] == first["id"]
    assert renamed["repository_url"] == first["repository_url"] and renamed["slug"] == first["slug"]
    assert client.patch(path, json={"repository_url": None}).json()["repository_url"] is None
    assert client.patch(path, json={}).status_code == 422
    assert client.patch(path, json={"name": None}).status_code == 422
    assert client.patch(path, json={"repository_url": "javascript:alert(1)"}).status_code == 422
    assert client.patch(path, json={"repository_url": "https://user:password@example.com/team"}).status_code == 422

    archived = client.post(f"{path}/archive").json()
    assert archived["archived_at"] and archived["provider_status"] == "pending_provisioning"
    assert client.post(f"{path}/archive").json()["archived_at"] == archived["archived_at"]
    assert next(row for row in client.get(base).json() if row["id"] == first["id"])["archived_at"]
    assert client.post(f"{path}/restore").json()["archived_at"] is None
    assert client.post(f"{path}/restore").json()["archived_at"] is None
    with Session(engine) as db:
        stored = db.get(WorkspaceProject, first["id"])
        assert stored.provider_space == reservation and stored.provider_status == "pending_provisioning"


def test_project_authorization_resolves_membership_and_workspace_pair(workspace_api):
    client, engine = workspace_api
    missing = f"{BASE}/{uuid4()}/projects"
    assert client.get(missing).status_code == 401
    assert client.post(missing, json={"name": "Anonymous"}).status_code == 401
    login(client, "project-owner")
    first = create_workspace(client, "First workspace")
    second = create_workspace(client, "Second workspace")
    first_base, second_base = [f"{BASE}/{workspace['id']}/projects" for workspace in (first, second)]
    first_project = create_project(client, first_base, "First project")
    second_project = create_project(client, second_base, "Second project")
    first_path = f"{first_base}/{first_project['id']}"
    wrong_pair = f"{first_base}/{second_project['id']}"
    assert [row["id"] for row in client.get(first_base).json()] == [first_project["id"]]
    assert client.get(wrong_pair).status_code == 404
    assert client.patch(wrong_pair, json={"name": "Forged"}).status_code == 404
    for action in ("archive", "restore"):
        assert client.post(f"{wrong_pair}/{action}").status_code == 404

    member = login(client, "project-member")
    admin = login(client, "project-admin")
    with Session(engine) as db:
        for user, role in ((member, "member"), (admin, "admin")):
            db.add(WorkspaceMembership(id=str(uuid4()), workspace_id=first["id"], user_id=user, role=role))
        db.commit()

    admin_project = create_project(client, first_base, "Created by admin")
    assert client.patch(first_path, json={"name": "Managed by admin"}).status_code == 200
    assert client.post(f"{first_path}/archive").status_code == 200
    assert client.post(f"{first_path}/restore").status_code == 200
    assert client.get(second_base).status_code == 404

    assert client.put(f"{first_path}/access/{member}").status_code == 204
    login(client, "project-member", register=False)
    assert {row["id"] for row in client.get(first_base).json()} == {first_project["id"]}
    assert client.get(f"{first_base}/{admin_project['id']}").status_code == 404
    assert client.get(first_path).json()["name"] == "Managed by admin"
    assert client.post(first_base, json={"name": "Forbidden"}).status_code == 403
    assert client.patch(first_path, json={"name": "Forbidden"}).status_code == 403
    assert all(client.post(f"{first_path}/{action}").status_code == 403 for action in ("archive", "restore"))
    assert client.get(wrong_pair).status_code == 404
    assert client.patch(wrong_pair, json={"name": "Forged"}).status_code == 404
    assert client.get(f"{second_base}/{second_project['id']}").status_code == 404


def test_workspace_project_provider_fields_are_server_only(demo_client):
    with demo_client(Settings(database_url="sqlite:///:memory:")) as client:
        demo_project = client.get("/api/projects/memora").json()
        assert demo_project["space"] == "team_nova"
        login(client, "workspace-project-owner")
        workspace = create_workspace(client, "Independent projects")
        base = f"{BASE}/{workspace['id']}/projects"
        project = create_project(client, base, "Pending project")
        path = f"{base}/{project['id']}"
        for field, value in {"space": "team_nova", "space_id": "team_nova", "provider_space": "team_nova",
                             "provider_status": "ready", "workspace_id": str(uuid4()), "user_id": str(uuid4()),
                             "created_by": str(uuid4()), "id": str(uuid4())}.items():
            data = {"name": "Forged", field: value}
            assert client.post(base, json=data).status_code == 422
            assert client.patch(path, json=data).status_code == 422
        assert client.get(path).json() == project
        assert client.get(f"{path}/memories").status_code == 404
        assert client.get("/api/projects/memora").status_code == 403
        assert client.get("/api/geniffy/status").status_code == 403
        assert client.post("/api/auth/login", json={"email": "operator@example.com",
                                                   "password": "demo-owner-test-password"}).status_code == 200
        assert client.get(f"/api/projects/{project['id']}").status_code == 404
        assert client.get("/api/projects/memora").json() == demo_project


def test_workspace_project_reservations_cannot_share_a_space_or_claim_readiness(workspace_api):
    client, engine = workspace_api
    owner = login(client, "reservation-owner")
    workspace = create_workspace(client, "Provider reservations")
    base = f"{BASE}/{workspace['id']}/projects"
    project = create_project(client, base, "Reserved")
    with Session(engine) as db:
        reserved = db.get(WorkspaceProject, project["id"]).provider_space
        for space, status in [(reserved, "pending_provisioning"), ("team_nova", "pending_provisioning"),
                              (f"memora-wp-{uuid4().hex}", "ready")]:
            project_id = uuid4()
            db.add(WorkspaceProject(id=str(project_id), workspace_id=workspace["id"], created_by=owner,
                                    name="Invalid reservation", slug=project_id.hex,
                                    provider_space=space, provider_status=status))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        assert db.scalar(select(func.count()).select_from(WorkspaceProject)) == 1
