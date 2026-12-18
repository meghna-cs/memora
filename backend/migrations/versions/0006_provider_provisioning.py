"""Add durable provisioning and credential metadata without rewriting projects."""
from alembic import op
import sqlalchemy as sa

revision = "0006_provider_provisioning"
down_revision = "0005_workspace_invitations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("uq_workspace_project_provider_binding", "workspace_project", ["id", "provider_space"], unique=True)
    op.create_table(
        "provisioning_job",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("target_space", sa.String(42), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), unique=True),
        sa.Column("provider_key_name", sa.String(100), unique=True),
        sa.Column("last_error_code", sa.String(32)),
        sa.Column("last_error_message", sa.String(200)),
        sa.Column("provider_request_id", sa.String(100)),
        sa.Column("requested_expiry", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["project_id", "target_space"], ["workspace_project.id", "workspace_project.provider_space"]),
        sa.CheckConstraint("status IN ('queued', 'running', 'verifying', 'ready', 'retryable_failure', "
                           "'operator_review', 'permanently_failed')", name=op.f("ck_provisioning_job_status_allowed")),
        sa.CheckConstraint("phase IN ('materialize', 'issue', 'reconcile', 'verify', 'retire')",
                           name=op.f("ck_provisioning_job_phase_allowed")),
    )
    active = sa.text("status IN ('queued', 'running', 'verifying', 'retryable_failure', 'operator_review')")
    op.create_index("uq_provisioning_job_active_project", "provisioning_job", ["project_id"], unique=True,
                    sqlite_where=active, postgresql_where=active)
    op.create_index("ix_provisioning_job_project_id", "provisioning_job", ["project_id"])
    op.create_index("ix_provisioning_job_queue", "provisioning_job", ["status", "available_at", "lease_until"])
    op.create_table(
        "project_credential",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(24), nullable=False),
        sa.Column("space", sa.String(42), nullable=False),
        sa.Column("provider_key_id", sa.BigInteger(), nullable=False),
        sa.Column("secret_ref", sa.String(100), nullable=False, unique=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("requested_expiry", sa.DateTime(timezone=True)),
        sa.Column("confirmed_expiry", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["project_id", "space"], ["workspace_project.id", "workspace_project.provider_space"]),
        sa.UniqueConstraint("project_id", "version"),
        sa.UniqueConstraint("provider", "space", "provider_key_id"),
        sa.CheckConstraint("status IN ('candidate', 'active', 'retiring', 'revoked')",
                           name=op.f("ck_project_credential_status_allowed")),
    )
    active_credential = sa.text("status = 'active'")
    op.create_index("uq_project_credential_active_project", "project_credential", ["project_id"], unique=True,
                    sqlite_where=active_credential, postgresql_where=active_credential)


def downgrade():
    raise RuntimeError("Downgrading would erase provisioning and revocation records. Restore a backup instead.")
