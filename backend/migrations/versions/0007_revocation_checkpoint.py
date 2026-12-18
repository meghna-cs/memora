"""Checkpoint provider revocation before deleting the stored secret."""
from alembic import op
import sqlalchemy as sa

revision = "0007_revocation_checkpoint"
down_revision = "0006_provider_provisioning"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("provisioning_job", sa.Column("revoked_key_id", sa.BigInteger()))


def downgrade():
    raise RuntimeError("Downgrading would erase revocation checkpoints. Restore a backup instead.")
