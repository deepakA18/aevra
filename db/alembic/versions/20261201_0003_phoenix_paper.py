"""Durable Phoenix paper quotes, trades, cash transfers and hedge fills."""

from alembic import context, op

from db.paper_schema_v1 import metadata

revision = "20261201_0003"
down_revision = "20260506_0002"
branch_labels = None
depends_on = None


def upgrade():
    metadata.create_all(op.get_bind(), checkfirst=not context.is_offline_mode())


def downgrade():
    metadata.drop_all(op.get_bind(), checkfirst=not context.is_offline_mode())
