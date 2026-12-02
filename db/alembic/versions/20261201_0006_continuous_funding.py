"""Add continuous carry indexes to the paper and private option ledgers."""

from alembic import op
from sqlalchemy import MetaData

from db.continuous_funding import continuous_index
from db.pilot_book import SCHEMA

revision = "20261201_0006"
down_revision = "20261201_0005"
branch_labels = None
depends_on = None


def upgrade():
    for schema in (None, SCHEMA):
        continuous_index.to_metadata(MetaData(), schema=schema).create(op.get_bind())


def downgrade():
    for schema in (SCHEMA, None):
        continuous_index.to_metadata(MetaData(), schema=schema).drop(op.get_bind())
