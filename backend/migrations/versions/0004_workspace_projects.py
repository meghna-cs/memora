"""Add workspace projects with server-owned pending provider reservations."""
from alembic import op
import sqlalchemy as sa

revision = "0004_workspace_projects"
down_revision = "0003_workspaces"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workspace_project",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("repository_url", sa.String(2083), nullable=True),
        sa.Column("slug", sa.String(81), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_space", sa.String(42), nullable=False),
        sa.Column("provider_status", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_project")),
        sa.UniqueConstraint("workspace_id", "slug", name=op.f("uq_workspace_project_workspace_id_slug")),
        sa.UniqueConstraint("provider_space", name=op.f("uq_workspace_project_provider_space")),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], name=op.f("fk_workspace_project_workspace_id_workspace")),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], name=op.f("fk_workspace_project_created_by_app_user")),
        sa.CheckConstraint("provider_space LIKE 'memora-wp-%' AND length(provider_space) = 42",
                           name=op.f("ck_workspace_project_provider_namespace")),
        sa.CheckConstraint("provider_status = 'pending_provisioning'", name=op.f("ck_workspace_project_provider_status")),
    )
    op.create_index(op.f("ix_workspace_project_workspace_archived"), "workspace_project", ["workspace_id", "archived_at"])


def downgrade():
    raise RuntimeError("Downgrading workspace projects would erase project and provider records. Restore a backup instead.")
