"""Frozen schema shared by the initial paper migration and dev auto-create."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
# Cash is stored in integer millionths of a paper USDC. Hedge quantities are SOL.
quotes = Table(
    "paper_quote",
    metadata,
    Column("id", String, primary_key=True),
    Column("owner", String, nullable=False, index=True),
    Column("position_id", String, nullable=False),
    Column("action", String, nullable=False),
    Column("strike", Integer, nullable=False),
    Column("kind", String, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("bid_micro", BigInteger, nullable=False),
    Column("ask_micro", BigInteger, nullable=False),
    Column("delta", Numeric(18, 9), nullable=False),
    Column("hourly_rate", Numeric(24, 12), nullable=False),
    Column("inputs", JSONB, nullable=False),
    Column("issued_ms", BigInteger, nullable=False),
    Column("expires_ms", BigInteger, nullable=False),
    CheckConstraint("quantity > 0 AND bid_micro >= 0 AND ask_micro >= bid_micro"),
    CheckConstraint("action IN ('buy','close') AND kind IN ('call','put')"),
)
trades = Table(
    "paper_trade",
    metadata,
    Column("id", ForeignKey("paper_quote.id"), primary_key=True),
    Column("position_id", String, nullable=False, index=True),
    Column("time_ms", BigInteger, nullable=False),
    Column("premium_micro", BigInteger, nullable=False),
    Column("funding_micro", BigInteger, nullable=False),
    Column("realized_pnl_micro", BigInteger, nullable=False),
    Column("hedge_target", Numeric(18, 9), nullable=False),
    Column("hedge_filled", Numeric(18, 9), nullable=False, server_default="0"),
)
transfers = Table(
    "paper_transfer",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("trade_id", ForeignKey("paper_trade.id")),
    Column("purpose", String, nullable=False),
    Column("debit", String, nullable=False, index=True),
    Column("credit", String, nullable=False, index=True),
    Column("amount_micro", BigInteger, nullable=False),
    CheckConstraint("amount_micro > 0 AND debit <> credit"),
    UniqueConstraint("trade_id", "purpose"),
)
fills = Table(
    "paper_hedge_fill",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("trade_id", ForeignKey("paper_trade.id"), nullable=False, index=True),
    Column("slot", BigInteger, nullable=False),
    Column("quantity_sol", Numeric(18, 9), nullable=False),
    Column("price_usd", Numeric, nullable=False),
    Column("best_price_usd", Numeric, nullable=False),
)
cursor = Table(
    "paper_book_cursor",
    metadata,
    Column("symbol", String, primary_key=True),
    Column("slot", BigInteger, nullable=False),
)
