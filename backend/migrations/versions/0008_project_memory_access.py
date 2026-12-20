"""Add encrypted project secrets and independently revocable MCP tokens."""

from alembic import op
import sqlalchemy as sa

revision = "0008_project_memory_access"
down_revision = "0007_revocation_checkpoint"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("provisioning_job", sa.Column("secret_backend", sa.String(20)))
    op.create_table(
        "project_secret",
        sa.Column("reference", sa.String(48), primary_key=True),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "project_mcp_token",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("session_digest", sa.String(64), sa.ForeignKey("user_session.token_hash", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("workspace_project.id"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_project_mcp_token_project_id", "project_mcp_token", ["project_id"])
    op.create_index("ix_project_mcp_token_session_digest", "project_mcp_token", ["session_digest"])


def downgrade():
    raise RuntimeError("Downgrading would erase project credentials and connection records. Restore a backup instead.")
