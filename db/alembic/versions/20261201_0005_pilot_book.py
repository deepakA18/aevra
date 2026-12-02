"""Isolate pilot option inventory, custody credits and marked targets from paper accounts."""

from alembic import op
from sqlalchemy.schema import CreateSchema, DropSchema

from db.pilot_book import SCHEMA, metadata

revision = "20261201_0005"
down_revision = "20261201_0004"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(CreateSchema(SCHEMA))
    metadata.create_all(op.get_bind(), checkfirst=False)


def downgrade():
    metadata.drop_all(op.get_bind(), checkfirst=False)
    op.execute(DropSchema(SCHEMA))
