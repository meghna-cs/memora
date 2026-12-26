"""Record non-secret metadata for project agent connections."""

from alembic import op
import sqlalchemy as sa


revision = "0011_agent_connections"
down_revision = "0010_managed_geniffy_binding"
branch_labels = depends_on = None


def upgrade():
    op.add_column("project_mcp_token", sa.Column("agent", sa.String(16), nullable=True))
    op.add_column("project_mcp_token", sa.Column("tool_count", sa.Integer(), nullable=True))
    op.add_column("project_mcp_token", sa.Column("last_operation_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("project_mcp_token", "last_operation_at")
    op.drop_column("project_mcp_token", "tool_count")
    op.drop_column("project_mcp_token", "agent")
