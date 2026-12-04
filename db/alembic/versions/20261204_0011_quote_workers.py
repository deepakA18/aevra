"""Persist devnet quote demand, model calibration and pending fee refills."""

from alembic import op

revision = "20261204_0011"
down_revision = "20261202_0010"
branch_labels = depends_on = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE aevra_quote_market (
            symbol text PRIMARY KEY,
            requested_at timestamptz,
            attempted_at timestamptz,
            retry boolean NOT NULL DEFAULT false,
            exponent double precision CHECK (exponent > 1),
            calibration_epoch bigint
        )
    """)
    op.execute("""
        CREATE TABLE aevra_fee_refill (
            payer text PRIMARY KEY, wire bytea, last_height bigint,
            attempted_at timestamptz NOT NULL
        )
    """)


def downgrade():
    op.drop_table("aevra_fee_refill")
    op.drop_table("aevra_quote_market")
