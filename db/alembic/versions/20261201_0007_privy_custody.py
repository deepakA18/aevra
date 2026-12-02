"""Bind private custody wallets and persist signed payout bytes before broadcasting."""

from alembic import op

from db.privy_custody import metadata

revision = "20261201_0007"
down_revision = "20261201_0006"
branch_labels = depends_on = None


def upgrade():
    metadata.create_all(op.get_bind(), checkfirst=False)


def downgrade():
    metadata.drop_all(op.get_bind(), checkfirst=False)
