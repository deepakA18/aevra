"""Persist on-chain maker hedge targets and bind a dedicated devnet subaccount."""

from alembic import op

from db.capped_risk import metadata

revision = "20261202_0009"
down_revision = "20261202_0008"
branch_labels = depends_on = None


def upgrade():
    metadata.create_all(op.get_bind())


def downgrade():
    metadata.drop_all(op.get_bind())
