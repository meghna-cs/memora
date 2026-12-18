"""Adopt the prototype metadata tables without changing existing rows."""
from alembic import context, op
import sqlalchemy as sa

from backend.migrations.legacy_schema import validate_legacy_schema

revision = "0001_demo_baseline"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    existing = set() if context.is_offline_mode() else validate_legacy_schema(op.get_bind())

    if "project" not in existing:
        op.create_table("project",
            sa.Column("id", sa.String(48), nullable=False), sa.Column("name", sa.String(), nullable=False),
            sa.Column("repository", sa.String(), nullable=False), sa.Column("space", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_project")),
            sa.UniqueConstraint("space", name=op.f("uq_project_space")))
    if "benchmark" not in existing:
        op.create_table("benchmark",
            sa.Column("id", sa.Integer(), nullable=False), sa.Column("project_id", sa.String(48), nullable=False),
            sa.Column("trial", sa.String(), nullable=False), sa.Column("condition", sa.String(), nullable=False),
            sa.Column("measurements", sa.JSON(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_benchmark")),
            sa.ForeignKeyConstraint(["project_id"], ["project.id"], name=op.f("fk_benchmark_project_id_project")),
            sa.UniqueConstraint("project_id", "trial", "condition", name=op.f("uq_benchmark_project_id_trial_condition")),
            sa.CheckConstraint("condition IN ('off', 'on')", name=op.f("ck_benchmark_condition_allowed")))
    if "retrieval" not in existing:
        op.create_table("retrieval",
            sa.Column("id", sa.Integer(), nullable=False), sa.Column("project_id", sa.String(48), nullable=False),
            sa.Column("mode", sa.String(), nullable=False), sa.Column("milliseconds", sa.Integer(), nullable=False),
            sa.Column("succeeded", sa.Boolean(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_retrieval")),
            sa.ForeignKeyConstraint(["project_id"], ["project.id"], name=op.f("fk_retrieval_project_id_project")))
        op.create_index(op.f("ix_retrieval_project_id"), "retrieval", ["project_id"])


def downgrade():
    raise RuntimeError("The prototype baseline cannot be removed without risking existing demo data.")
