"""Add explicit project access and project-scoped analytics metadata."""

from alembic import op
import sqlalchemy as sa

revision = "0009_workspace_dashboard"
down_revision = "0008_project_memory_access"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workspace_project_grant",
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("workspace_project.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("membership_id", sa.Uuid(), sa.ForeignKey("workspace_membership.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_workspace_project_grant_membership_id", "workspace_project_grant", ["membership_id"])
    op.execute(sa.text("""
        INSERT INTO workspace_project_grant (project_id, membership_id)
        SELECT p.id, m.id FROM workspace_project AS p
        JOIN workspace_membership AS m ON m.workspace_id = p.workspace_id AND m.user_id = p.created_by
    """))
    op.create_table(
        "workspace_benchmark",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("workspace_project.id", ondelete="CASCADE"), nullable=False),
        sa.Column("trial", sa.String(), nullable=False),
        sa.Column("condition", sa.String(), nullable=False),
        sa.Column("measurements", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "trial", "condition"),
        sa.CheckConstraint("condition IN ('off', 'on')", name=op.f("ck_workspace_benchmark_condition_allowed")),
    )
    op.create_table(
        "workspace_retrieval",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("workspace_project.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("milliseconds", sa.Integer(), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workspace_retrieval_project_created", "workspace_retrieval", ["project_id", "created_at"])


def downgrade():
    raise RuntimeError("Downgrading would discard project access restrictions and analytics records.")
