"""Bind each underlying to a dedicated hedge subaccount and order same-slot fills."""

from alembic import op

revision = "20261202_0010"
down_revision = "20261202_0009"
branch_labels = depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE aevra_devnet_hedge_binding ADD COLUMN IF NOT EXISTS symbol VARCHAR NOT NULL DEFAULT 'SOL'"
    )
    op.execute(
        "ALTER TABLE aevra_devnet_hedge_binding DROP CONSTRAINT IF EXISTS aevra_devnet_hedge_binding_vault_key"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS aevra_hedge_market ON aevra_devnet_hedge_binding(vault,symbol)"
    )
    op.execute(
        "ALTER TABLE aevra_devnet_fills ADD COLUMN IF NOT EXISTS tx_order INTEGER NOT NULL DEFAULT 0"
    )


def downgrade():
    op.execute("ALTER TABLE aevra_devnet_hedge_binding ADD UNIQUE(vault)")
    op.execute("DROP INDEX aevra_hedge_market")
    op.drop_column("aevra_devnet_hedge_binding", "symbol")
    op.drop_column("aevra_devnet_fills", "tx_order")
