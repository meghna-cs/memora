"""Create accounts and server-side browser sessions."""
from alembic import context, op
import sqlalchemy as sa

from backend.migrations.legacy_schema import validate_legacy_schema

revision = "0002_identity"
down_revision = "0001_demo_baseline"
branch_labels = None
depends_on = None


def upgrade():
    if not context.is_offline_mode():
        connection = op.get_bind()
        tables = set(sa.inspect(connection).get_table_names())
        unexpected = tables & {"app_user", "user_session"}
        if unexpected:
            raise RuntimeError(
                f"Revision 0002_identity is pending but identity tables already exist: {', '.join(sorted(unexpected))}. "
                "No identity tables were changed. This can be an interrupted migration. Stop writers, save a backup, "
                "and restore a verified pre-0002 backup to a separate database or have an operator reconcile the "
                "identity schema, data, and revision. Do not drop or stamp these tables to force the upgrade."
            )
        # Older installers stamped 0001 after checking column names alone.
        validate_legacy_schema(connection, require_all=True)
    op.create_table("app_user",
        sa.Column("id", sa.String(36), nullable=False), sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False), sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_user")),
        sa.UniqueConstraint("email", name=op.f("uq_app_user_email")),
        sa.CheckConstraint("status IN ('active', 'disabled')", name=op.f("ck_app_user_status_allowed")))
    op.create_table("user_session",
        sa.Column("token_hash", sa.String(64), nullable=False), sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("token_hash", name=op.f("pk_user_session")),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE",
                                name=op.f("fk_user_session_user_id_app_user")))
    op.create_index(op.f("ix_user_session_user_id"), "user_session", ["user_id"])
    op.create_index(op.f("ix_user_session_expires_at"), "user_session", ["expires_at"])


def downgrade():
    raise RuntimeError("Downgrading identity would erase accounts and sessions. Restore a backup instead.")
