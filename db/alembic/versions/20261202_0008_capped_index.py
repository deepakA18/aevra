"""Index finalized program trades independently of the paper and private books."""

from alembic import op

from db.capped_index import metadata

revision = "20261202_0008"
down_revision = "20261201_0007"
branch_labels = depends_on = None


def upgrade():
    metadata.create_all(op.get_bind())


def downgrade():
    metadata.drop_all(op.get_bind())
