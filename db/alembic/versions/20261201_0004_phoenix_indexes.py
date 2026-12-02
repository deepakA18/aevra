"""Persist Phoenix funding indexes and the opening index for each new lot."""

from alembic import context, op

from db.phoenix_state_v2 import metadata

revision = "20261201_0004"
down_revision = "20261201_0003"
branch_labels = None
depends_on = None


def upgrade():
    metadata.create_all(op.get_bind(), checkfirst=not context.is_offline_mode())


def downgrade():
    metadata.drop_all(op.get_bind(), checkfirst=not context.is_offline_mode())
