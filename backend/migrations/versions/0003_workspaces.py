"""Create workspaces and workspace memberships."""
from alembic import op
import sqlalchemy as sa

revision = "0003_workspaces"
down_revision = "0002_identity"
branch_labels = None
depends_on = None

OWNER_FK = "fk_workspace_id_workspace_membership"


def upgrade():
    sqlite = op.get_context().dialect.name == "sqlite"
    # SQLite cannot add a foreign key with ALTER TABLE, but accepts a forward reference.
    owner = [sa.ForeignKeyConstraint(["id"], ["workspace_membership.owner_workspace_id"],
                                    name=op.f(OWNER_FK), deferrable=True, initially="DEFERRED")] if sqlite else []
    op.create_table(
        "workspace",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(81), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace")),
        sa.UniqueConstraint("slug", name=op.f("uq_workspace_slug")),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], name=op.f("fk_workspace_created_by_app_user")),
        *owner,
    )
    op.create_table(
        "workspace_membership",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("owner_workspace_id", sa.Uuid(), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_membership")),
        sa.UniqueConstraint("workspace_id", "user_id", name=op.f("uq_workspace_membership_workspace_id_user_id")),
        sa.UniqueConstraint("owner_workspace_id", name=op.f("uq_workspace_membership_owner_workspace_id")),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], name=op.f("fk_workspace_membership_workspace_id_workspace")),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], name=op.f("fk_workspace_membership_user_id_app_user")),
        sa.CheckConstraint("role IN ('owner', 'admin', 'member')", name=op.f("ck_workspace_membership_role_allowed")),
        sa.CheckConstraint("(role = 'owner' AND owner_workspace_id IS NOT NULL AND owner_workspace_id = workspace_id) "
                           "OR (role <> 'owner' AND owner_workspace_id IS NULL)",
                           name=op.f("ck_workspace_membership_owner_workspace")),
    )
    op.create_index(op.f("ix_workspace_membership_user_id"), "workspace_membership", ["user_id"])
    if not sqlite:
        op.create_foreign_key(op.f(OWNER_FK), "workspace", "workspace_membership", ["id"], ["owner_workspace_id"],
                              deferrable=True, initially="DEFERRED")


def downgrade():
    raise RuntimeError("Downgrading workspaces would erase workspace and membership records. Restore a backup instead.")
