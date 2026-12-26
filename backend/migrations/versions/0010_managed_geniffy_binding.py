"""Bind newly enrolled projects to one approved Geniffy account."""

from alembic import op
import sqlalchemy as sa

revision = "0010_managed_geniffy_binding"
down_revision = "0009_workspace_dashboard"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspace_project", sa.Column("provider_account_binding", sa.Uuid(), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE FUNCTION memora_keep_provider_binding() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.provider_account_binding IS DISTINCT FROM OLD.provider_account_binding THEN
                    RAISE EXCEPTION 'Project provider binding is immutable' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER workspace_project_keep_provider_binding
            BEFORE UPDATE OF provider_account_binding ON workspace_project FOR EACH ROW
            EXECUTE FUNCTION memora_keep_provider_binding()
        """)
    elif op.get_bind().dialect.name == "sqlite":
        op.execute("""
            CREATE TRIGGER workspace_project_keep_provider_binding
            BEFORE UPDATE OF provider_account_binding ON workspace_project
            WHEN NEW.provider_account_binding IS NOT OLD.provider_account_binding
            BEGIN SELECT RAISE(ABORT, 'Project provider binding is immutable'); END
        """)


def downgrade():
    raise RuntimeError("Keep the managed Geniffy binding schema and use a compatible application build.")
