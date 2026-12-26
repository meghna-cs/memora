"""Add opt-in account MCP credentials and explicit membership-bound grants."""
from alembic import op
import sqlalchemy as sa

revision = "0012_account_agent_connections"
down_revision = "0011_agent_connections"
branch_labels = depends_on = None


def upgrade():
    op.create_table("agent_connection",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("agent", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
        sa.Column("tool_count", sa.Integer()),
        sa.Column("last_operation_at", sa.DateTime(timezone=True)))
    op.create_index("ix_agent_connection_user_id", "agent_connection", ["user_id"])
    op.create_table("agent_project_grant",
        sa.Column("connection_id", sa.Uuid(), sa.ForeignKey("agent_connection.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("workspace_project.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("membership_id", sa.Uuid(), sa.ForeignKey("workspace_membership.id", ondelete="CASCADE"), nullable=False))
    op.create_index("ix_agent_project_grant_membership_id", "agent_project_grant", ["membership_id"])


def downgrade():
    raise RuntimeError("Downgrading would destroy account connections. Preserve the additive schema.")
