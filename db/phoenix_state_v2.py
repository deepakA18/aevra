"""Phoenix funding checkpoints. Amounts use USDC per one-SOL option contract."""

from sqlalchemy import BigInteger, Column, Index, Integer, MetaData, Numeric, String, Table, text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
funding = Table(
    "phoenix_funding_index",
    metadata,
    Column("strike", Integer, primary_key=True),
    Column("kind", String, primary_key=True),
    Column("index_rate_ms", Numeric, nullable=False),
    Column("rate", Numeric(24, 12), nullable=False),
    Column("updated_ms", BigInteger, nullable=False),
    Column("source_ms", BigInteger, nullable=False),
)
basis = Table(
    "phoenix_lot_funding_basis",
    metadata,
    Column("position_id", String, primary_key=True),
    Column("index_rate_ms", Numeric, nullable=False),
)

rebalance = Table(
    "phoenix_paper_rebalance",
    metadata,
    Column("symbol", String, primary_key=True),
    Column("source_ms", BigInteger, nullable=False),
    Column("target", Numeric(24, 9), nullable=False),
    Column("filled", Numeric(24, 9), nullable=False),
)
rebalance_fills = Table(
    "phoenix_paper_rebalance_fill",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("slot", BigInteger, nullable=False),
    Column("quantity_sol", Numeric(24, 9), nullable=False),
    Column("price_usd", Numeric, nullable=False),
    Column("best_price_usd", Numeric, nullable=False),
)

events = Table(
    "phoenix_paper_event",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("owner", String, nullable=False, index=True),
    Column("kind", String, nullable=False),
    Column("trade_id", String, nullable=False),
)

# Operator-only journal. An ambiguous signature keeps the account reserved.

pilot_orders = Table(
    "phoenix_pilot_order",
    metadata,
    Column("id", String, primary_key=True),
    Column("scope", String, nullable=False),
    Column("side", String, nullable=False),
    Column("quantity", String, nullable=False),
    Column("state", String, nullable=False),
    Column("signed", JSONB),
    Column("execution", JSONB),
    Index(
        "phoenix_one_unresolved_order",
        "scope",
        unique=True,
        postgresql_where=text("state IN ('queued','signed','unknown')"),
    ),
)
