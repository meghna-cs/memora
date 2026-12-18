"""Add workspace invitations without updating existing rows."""
from alembic import op
import sqlalchemy as sa

revision = "0005_workspace_invitations"
down_revision = "0004_workspace_projects"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workspace_invitation",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("invited_email", sa.String(254), nullable=False),
        sa.Column("invited_user_id", sa.String(36)),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("invited_role", sa.String(16), nullable=False),
        sa.Column("invited_by", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("declined_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_invitation")),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], name=op.f("fk_workspace_invitation_workspace_id_workspace")),
        sa.ForeignKeyConstraint(["invited_user_id"], ["app_user.id"], name=op.f("fk_workspace_invitation_invited_user_id_app_user")),
        sa.ForeignKeyConstraint(["invited_by"], ["app_user.id"], name=op.f("fk_workspace_invitation_invited_by_app_user")),
        sa.UniqueConstraint("token_digest", name=op.f("uq_workspace_invitation_token_digest")),
        sa.CheckConstraint("invited_role IN ('admin', 'member')", name=op.f("ck_workspace_invitation_role_allowed")),
        sa.CheckConstraint("status IN ('pending', 'accepted', 'declined', 'revoked', 'expired')",
                           name=op.f("ck_workspace_invitation_status_allowed")),
    )
    op.create_index("ix_workspace_invitation_workspace_status", "workspace_invitation", ["workspace_id", "status"])
    pending = sa.text("status = 'pending'")
    op.create_index("uq_workspace_invitation_pending_email", "workspace_invitation", ["workspace_id", "invited_email"],
                    unique=True, sqlite_where=pending, postgresql_where=pending)


def downgrade():
    raise RuntimeError("Downgrading workspace invitations would erase invitation history. Restore a backup instead.")
