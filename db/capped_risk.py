"""Finalized inventory marks and the devnet venue account dedicated to that maker."""

from sqlalchemy import BigInteger, Column, Index, MetaData, Numeric, String, Table

metadata = MetaData()
targets = Table(
    "aevra_devnet_targets",
    metadata,
    Column("vault", String, primary_key=True),
    Column("symbol", String, primary_key=True),
    Column("slot", BigInteger, nullable=False),
    Column("source_ms", BigInteger, nullable=False),
    Column("contracts", BigInteger, nullable=False),
    Column("target", Numeric(24, 9)),
)
binding = Table(
    "aevra_devnet_hedge_binding",
    metadata,
    Column("scope", String, primary_key=True),
    Column("vault", String, nullable=False),
    Column("symbol", String, nullable=False, server_default="SOL"),
)

Index("aevra_hedge_market", binding.c.vault, binding.c.symbol, unique=True)
